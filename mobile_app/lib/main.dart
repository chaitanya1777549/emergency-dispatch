import 'dart:async';
import 'dart:convert';
import 'dart:math';

import 'package:flutter/material.dart';
import 'package:geolocator/geolocator.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';
import 'package:speech_to_text/speech_to_text.dart';

void main() {
  runApp(const Ap108SosApp());
}

class Ap108SosApp extends StatelessWidget {
  const Ap108SosApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'Rakshak-108 Voice SOS',
      debugShowCheckedModeBanner: false,
      theme: ThemeData(
        useMaterial3: true,
        scaffoldBackgroundColor: const Color(0xFFF3EAE0),
        colorScheme: ColorScheme.fromSeed(
          seedColor: const Color(0xFF362017),
          primary: const Color(0xFF362017),
          secondary: const Color(0xFF8B4D2B),
          surface: const Color(0xFFFFFDF9),
        ),
      ),
      home: const VoiceSosHomePage(),
      // App title branded cleanly
    );
  }
}

class VoiceSosHomePage extends StatefulWidget {
  const VoiceSosHomePage({super.key});

  @override
  State<VoiceSosHomePage> createState() => _VoiceSosHomePageState();
}

class _VoiceSosHomePageState extends State<VoiceSosHomePage> {
  static const _defaultUrl = 'https://ap108-emergency-backend.onrender.com';
  static const _urlPrefKey = 'ap108_backend_url';
  static const _devPrefKey = 'ap108_device_id';

  final SpeechToText _speech = SpeechToText();
  final TextEditingController _transcriptCtrl = TextEditingController();
  final TextEditingController _urlCtrl = TextEditingController(text: _defaultUrl);

  bool _speechReady = false;
  bool _isListening = false;
  bool _isSending = false;
  bool _showServerSettings = false;
  bool? _serverReachable;
  String _localeId = 'en_IN';
  String _deviceId = 'ANDROID-01';
  double? _lat;
  double? _lon;
  String _gpsStatus = 'Checking phone GPS...';
  String? _errorMsg;

  // Tracked response state from backend
  String? _trackedIncidentId;
  String? _trackedTitle;
  String? _trackedZone;
  String? _vulnerableReason;
  String _dispatchStage = '';
  List<String> _assignedUnits = [];
  Timer? _pollTimer;

  @override
  void initState() {
    super.initState();
    _bootstrap();
  }

  @override
  void dispose() {
    _pollTimer?.cancel();
    _speech.stop();
    _transcriptCtrl.dispose();
    _urlCtrl.dispose();
    super.dispose();
  }

  Future<void> _bootstrap() async {
    final prefs = await SharedPreferences.getInstance();
    final savedUrl = prefs.getString(_urlPrefKey);
    var savedDev = prefs.getString(_devPrefKey);
    if (savedDev == null || savedDev.isEmpty) {
      const chars = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789';
      final rnd = Random();
      savedDev = 'MOB-${List.generate(4, (_) => chars[rnd.nextInt(chars.length)]).join()}';
      await prefs.setString(_devPrefKey, savedDev);
    }
    if (!mounted) return;
    setState(() {
      _urlCtrl.text = (savedUrl != null && savedUrl.isNotEmpty) ? savedUrl : _defaultUrl;
      _deviceId = savedDev!;
    });

    await Future.wait([
      _initSpeech(),
      _initLocation(),
      _checkServerHealth(),
    ]);
  }

  Future<void> _initSpeech() async {
    try {
      final ok = await _speech.initialize(
        onStatus: (status) {
          if (!mounted) return;
          if (status == 'done' || status == 'notListening') {
            setState(() => _isListening = false);
          }
        },
        onError: (err) {
          if (!mounted) return;
          setState(() {
            _isListening = false;
            _errorMsg = 'Voice recognition: ${err.errorMsg}. You can retry or edit text below.';
          });
        },
      );
      if (mounted) setState(() => _speechReady = ok);
    } catch (_) {
      if (mounted) setState(() => _speechReady = false);
    }
  }

  Future<void> _initLocation() async {
    try {
      var perm = await Geolocator.checkPermission();
      if (perm == LocationPermission.denied) {
        perm = await Geolocator.requestPermission();
      }
      if (perm == LocationPermission.denied || perm == LocationPermission.deniedForever) {
        if (mounted) setState(() => _gpsStatus = 'Voice Landmark Mode (speak area name)');
        return;
      }
      final pos = await Geolocator.getCurrentPosition(
        locationSettings: const LocationSettings(
          accuracy: LocationAccuracy.high,
          timeLimit: Duration(seconds: 7),
        ),
      );
      if (!mounted) return;
      setState(() {
        _lat = pos.latitude;
        _lon = pos.longitude;
        _gpsStatus = 'GPS Locked (${pos.latitude.toStringAsFixed(4)}, ${pos.longitude.toStringAsFixed(4)})';
      });
    } catch (_) {
      if (mounted) setState(() => _gpsStatus = 'Voice Landmark Mode (speak area name)');
    }
  }

  String get _cleanBaseUrl => _urlCtrl.text.trim().replaceAll(RegExp(r'/+$'), '');

  Future<void> _saveServerUrl(String url) async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(_urlPrefKey, url.trim().replaceAll(RegExp(r'/+$'), ''));
    await _checkServerHealth();
  }

  Future<void> _checkServerHealth() async {
    if (_cleanBaseUrl.isEmpty) return;
    try {
      final resp = await http
          .get(Uri.parse('$_cleanBaseUrl/api/health'))
          .timeout(const Duration(seconds: 5));
      if (!mounted) return;
      setState(() => _serverReachable = resp.statusCode == 200);
    } catch (_) {
      if (mounted) setState(() => _serverReachable = false);
    }
  }

  Future<void> _toggleListening() async {
    setState(() => _errorMsg = null);
    if (_isListening) {
      await _speech.stop();
      if (mounted) setState(() => _isListening = false);
      return;
    }

    if (!_speechReady) {
      await _initSpeech();
    }
    if (!_speechReady) {
      setState(() => _errorMsg = 'Speech service unavailable on this device — type message below or enable Google Speech Services.');
      return;
    }

    final existingPrefix = _transcriptCtrl.text.trim();
    setState(() => _isListening = true);
    await _speech.listen(
      localeId: _localeId,
      listenFor: const Duration(seconds: 45),
      pauseFor: const Duration(seconds: 4),
      listenOptions: SpeechListenOptions(partialResults: true),
      onResult: (res) {
        if (!mounted) return;
        final spoken = res.recognizedWords.trim();
        final combined = existingPrefix.isEmpty ? spoken : '$existingPrefix $spoken';
        setState(() {
          _transcriptCtrl.text = combined;
          _transcriptCtrl.selection = TextSelection.fromPosition(
            TextPosition(offset: _transcriptCtrl.text.length),
          );
        });
      },
    );
  }

  Future<void> _sendAlert() async {
    if (_isListening) {
      await _speech.stop();
      setState(() => _isListening = false);
    }
    final txt = _transcriptCtrl.text.trim();
    if (txt.isEmpty) {
      setState(() => _errorMsg = 'Record a voice message first before clicking Send.');
      return;
    }

    setState(() {
      _isSending = true;
      _errorMsg = null;
    });

    try {
      final body = <String, dynamic>{
        'raw_text': txt,
        'device_id': _deviceId,
        'source_channel': 'MOBILE_SOS',
      };
      if (_lat != null && _lon != null) {
        body['lat'] = _lat;
        body['lon'] = _lon;
      }

      final resp = await http
          .post(
            Uri.parse('$_cleanBaseUrl/api/intake/signal'),
            headers: {'Content-Type': 'application/json'},
            body: jsonEncode(body),
          )
          .timeout(const Duration(seconds: 15));

      if (resp.statusCode != 200) {
        throw Exception('Server returned HTTP ${resp.statusCode}: ${resp.body}');
      }

      final data = jsonDecode(resp.body) as Map<String, dynamic>;
      _applyServerState(data, receiptOverride: data['intake_receipt'] as Map<String, dynamic>?);
      _transcriptCtrl.clear();
      _startDispatchPolling();
    } catch (e) {
      setState(() {
        _serverReachable = false;
        _errorMsg = 'Could not reach server at $_cleanBaseUrl. Check Wi-Fi or HTTPS URL.';
      });
    } finally {
      if (mounted) setState(() => _isSending = false);
    }
  }

  void _startDispatchPolling() {
    _pollTimer?.cancel();
    if (_trackedIncidentId == null) return;
    _pollTimer = Timer.periodic(const Duration(seconds: 3), (_) async {
      final tid = _trackedIncidentId;
      if (tid == null || _cleanBaseUrl.isEmpty) return;
      try {
        final resp = await http
            .get(Uri.parse('$_cleanBaseUrl/api/sos/track/${Uri.encodeComponent(tid)}'))
            .timeout(const Duration(seconds: 4));
        if (resp.statusCode == 200 && mounted) {
          _applyTrackingPayload(jsonDecode(resp.body) as Map<String, dynamic>);
        }
      } catch (_) {
        // Ignore transient network drops while polling
      }
    });
  }

  void _applyServerState(
    Map<String, dynamic> data, {
    Map<String, dynamic>? receiptOverride,
  }) {
    final tracking = data['tracking'] as Map<String, dynamic>?;
    if (tracking != null) {
      _applyTrackingPayload(tracking, receiptOverride: receiptOverride);
      return;
    }
    final targetId = (receiptOverride?['incident_id'] as String?) ?? _trackedIncidentId;
    if (targetId == null) return;
    setState(() {
      _serverReachable = true;
      _trackedIncidentId = targetId;
      _trackedTitle = receiptOverride?['incident_title'] as String?;
      _vulnerableReason = receiptOverride?['vulnerable_reason'] as String?;
      _dispatchStage = 'Signal logged — checking unit dispatch...';
    });
  }

  void _applyTrackingPayload(
    Map<String, dynamic> track, {
    Map<String, dynamic>? receiptOverride,
  }) {
    final targetId = (track['incident_id'] as String?) ??
        (receiptOverride?['incident_id'] as String?) ??
        _trackedIncidentId;
    if (targetId == null) return;

    final rawStage = (track['stage'] as String?) ?? 'QUEUED';
    final assigned = (track['assigned_units'] as List<dynamic>? ?? [])
        .cast<Map<String, dynamic>>();

    String stage = 'Processing dispatch recommendation...';
    if (rawStage == 'RESOLVED') {
      stage = 'Emergency marked completed.';
      _pollTimer?.cancel();
    } else if (rawStage == 'DISPATCHED') {
      stage = 'Help Dispatched — Units En Route!';
    } else if (rawStage == 'AWAITING_COMMANDER') {
      stage = 'Units Selected — Awaiting Commander Approval';
    }

    final units = assigned
        .map((u) => '${u['unit_callsign']} (~${((u['eta_min'] as num?) ?? 0).round()} min)')
        .toList();

    setState(() {
      _serverReachable = true;
      _trackedIncidentId = targetId;
      _trackedTitle = (track['title'] as String?) ?? (receiptOverride?['incident_title'] as String?);
      _trackedZone = track['zone'] as String?;
      _vulnerableReason = (track['vulnerable_reason'] as String?) ??
          (receiptOverride?['vulnerable_reason'] as String?);
      _dispatchStage = stage;
      _assignedUnits = units;
    });
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: SafeArea(
        child: SingleChildScrollView(
          padding: const EdgeInsets.all(16),
          child: Center(
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 460),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  // Header Card
                  Container(
                    padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 14),
                    decoration: BoxDecoration(
                      color: const Color(0xFF2B1810),
                      borderRadius: BorderRadius.circular(18),
                      border: Border.all(color: const Color(0xFF5C3422)),
                    ),
                    child: Row(
                      children: [
                        Container(
                          width: 40,
                          height: 40,
                          decoration: BoxDecoration(
                            color: const Color(0xFF4A2C20),
                            borderRadius: BorderRadius.circular(12),
                            border: Border.all(color: const Color(0xFF7A4B36)),
                          ),
                          child: const Icon(Icons.shield, color: Color(0xFFE6C9A8), size: 22),
                        ),
                        const SizedBox(width: 12),
                        const Expanded(
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text(
                                'Rakshak-108 Voice SOS',
                                style: TextStyle(
                                  color: Color(0xFFFFFDF9),
                                  fontSize: 16,
                                  fontWeight: FontWeight.w800,
                                ),
                              ),
                              Text(
                                'Visakhapatnam & Vizianagaram',
                                style: TextStyle(color: Color(0xFFD5BEA4), fontSize: 11),
                              ),
                            ],
                          ),
                        ),
                        InkWell(
                          onTap: () => setState(() => _showServerSettings = !_showServerSettings),
                          borderRadius: BorderRadius.circular(10),
                          child: Container(
                            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
                            decoration: BoxDecoration(
                              color: const Color(0xFF362017),
                              borderRadius: BorderRadius.circular(10),
                              border: Border.all(color: const Color(0xFF7A4B36)),
                            ),
                            child: Row(
                              mainAxisSize: MainAxisSize.min,
                              children: [
                                Icon(
                                  _serverReachable == true
                                      ? Icons.cloud_done
                                      : _serverReachable == false
                                          ? Icons.cloud_off
                                          : Icons.settings,
                                  color: const Color(0xFFE6C9A8),
                                  size: 14,
                                ),
                                const SizedBox(width: 5),
                                Text(
                                  _serverReachable == true
                                      ? 'Online'
                                      : _serverReachable == false
                                          ? 'Offline'
                                          : 'Server',
                                  style: const TextStyle(
                                    color: Color(0xFFFFFDF9),
                                    fontSize: 11,
                                    fontWeight: FontWeight.w700,
                                  ),
                                ),
                              ],
                            ),
                          ),
                        ),
                      ],
                    ),
                  ),

                  if (_showServerSettings) ...[
                    const SizedBox(height: 12),
                    Container(
                      padding: const EdgeInsets.all(14),
                      decoration: BoxDecoration(
                        color: const Color(0xFFFFFDF9),
                        borderRadius: BorderRadius.circular(16),
                        border: Border.all(color: const Color(0xFFCBB59D)),
                      ),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          const Text(
                            'Backend Server URL (LAN IP or Deployed HTTPS)',
                            style: TextStyle(
                              fontSize: 11,
                              fontWeight: FontWeight.w700,
                              color: Color(0xFF4E2E20),
                            ),
                          ),
                          const SizedBox(height: 8),
                          Row(
                            children: [
                              Expanded(
                                child: TextField(
                                  controller: _urlCtrl,
                                  style: const TextStyle(fontSize: 13, color: Color(0xFF2B1810)),
                                  decoration: InputDecoration(
                                    isDense: true,
                                    filled: true,
                                    fillColor: const Color(0xFFFAF3E8),
                                    border: OutlineInputBorder(
                                      borderRadius: BorderRadius.circular(10),
                                      borderSide: const BorderSide(color: Color(0xFFCBB59D)),
                                    ),
                                  ),
                                ),
                              ),
                              const SizedBox(width: 8),
                              ElevatedButton(
                                onPressed: () => _saveServerUrl(_urlCtrl.text),
                                style: ElevatedButton.styleFrom(
                                  backgroundColor: const Color(0xFF362017),
                                  foregroundColor: const Color(0xFFFFFDF9),
                                  padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
                                  shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
                                ),
                                child: const Text('Save', style: TextStyle(fontSize: 12, fontWeight: FontWeight.w700)),
                              ),
                            ],
                          ),
                        ],
                      ),
                    ),
                  ],

                  const SizedBox(height: 12),

                  // GPS & Language Strip
                  Container(
                    padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
                    decoration: BoxDecoration(
                      color: const Color(0xFFFFFDF9),
                      borderRadius: BorderRadius.circular(14),
                      border: Border.all(color: const Color(0xFFCBB59D)),
                    ),
                    child: Row(
                      children: [
                        const Icon(Icons.location_on, size: 16, color: Color(0xFF7A4B36)),
                        const SizedBox(width: 6),
                        Expanded(
                          child: Text(
                            _gpsStatus,
                            style: const TextStyle(fontSize: 11, fontWeight: FontWeight.w600, color: Color(0xFF4E2E20)),
                          ),
                        ),
                        SegmentedButton<String>(
                          segments: const [
                            ButtonSegment(value: 'en_IN', label: Text('EN', style: TextStyle(fontSize: 11))),
                            ButtonSegment(value: 'te_IN', label: Text('TE', style: TextStyle(fontSize: 11))),
                          ],
                          selected: {_localeId},
                          onSelectionChanged: (s) => setState(() => _localeId = s.first),
                          style: ButtonStyle(
                            visualDensity: VisualDensity.compact,
                            backgroundColor: WidgetStateProperty.resolveWith((states) {
                              return states.contains(WidgetState.selected)
                                  ? const Color(0xFF362017)
                                  : const Color(0xFFFAF3E8);
                            }),
                            foregroundColor: WidgetStateProperty.resolveWith((states) {
                              return states.contains(WidgetState.selected)
                                  ? const Color(0xFFFFFDF9)
                                  : const Color(0xFF362017);
                            }),
                          ),
                        ),
                      ],
                    ),
                  ),

                  const SizedBox(height: 14),

                  // Main Voice-to-Text + Send Card
                  Container(
                    padding: const EdgeInsets.all(20),
                    decoration: BoxDecoration(
                      color: const Color(0xFFFFFDF9),
                      borderRadius: BorderRadius.circular(20),
                      border: Border.all(color: const Color(0xFFCBB59D), width: 1.5),
                    ),
                    child: Column(
                      children: [
                        const Text(
                          'Tap Microphone & Speak Emergency',
                          style: TextStyle(
                            fontSize: 16,
                            fontWeight: FontWeight.w800,
                            color: Color(0xFF2B1810),
                          ),
                        ),
                        const SizedBox(height: 4),
                        const Text(
                          'Speech converts automatically to text below. Review and tap Send.',
                          textAlign: TextAlign.center,
                          style: TextStyle(fontSize: 12, color: Color(0xFF5D4037)),
                        ),
                        const SizedBox(height: 20),

                        // Giant Espresso Voice Button
                        GestureDetector(
                          onTap: _isSending ? null : _toggleListening,
                          child: AnimatedContainer(
                            duration: const Duration(milliseconds: 220),
                            width: 128,
                            height: 128,
                            decoration: BoxDecoration(
                              shape: BoxShape.circle,
                              color: _isListening ? const Color(0xFF2B1810) : const Color(0xFF362017),
                              border: Border.all(
                                color: _isListening ? const Color(0xFF8B4D2B) : const Color(0xFFCBB59D),
                                width: _isListening ? 6 : 4,
                              ),
                              boxShadow: const [
                                BoxShadow(
                                  color: Color(0x332B1810),
                                  blurRadius: 14,
                                  offset: Offset(0, 6),
                                ),
                              ],
                            ),
                            child: Column(
                              mainAxisAlignment: MainAxisAlignment.center,
                              children: [
                                Icon(
                                  _isListening ? Icons.stop_rounded : Icons.mic_rounded,
                                  color: const Color(0xFFFFFDF9),
                                  size: 42,
                                ),
                                const SizedBox(height: 4),
                                Text(
                                  _isListening ? 'TAP STOP' : 'SPEAK',
                                  style: const TextStyle(
                                    color: Color(0xFFFFFDF9),
                                    fontSize: 12,
                                    fontWeight: FontWeight.w800,
                                    letterSpacing: 1.0,
                                  ),
                                ),
                              ],
                            ),
                          ),
                        ),

                        const SizedBox(height: 20),

                        // Live Converted Text Preview
                        TextField(
                          controller: _transcriptCtrl,
                          maxLines: 3,
                          minLines: 2,
                          style: const TextStyle(fontSize: 14, color: Color(0xFF2B1810)),
                          decoration: InputDecoration(
                            labelText: 'Converted Voice Message',
                            labelStyle: const TextStyle(fontSize: 12, color: Color(0xFF6D4C41)),
                            hintText: 'Your spoken words appear here automatically...',
                            hintStyle: const TextStyle(fontSize: 12, color: Color(0xFF9E8574)),
                            filled: true,
                            fillColor: const Color(0xFFFAF3E8),
                            suffixIcon: _transcriptCtrl.text.isNotEmpty
                                ? IconButton(
                                    icon: const Icon(Icons.clear, size: 18, color: Color(0xFF6D4C41)),
                                    onPressed: () => setState(() => _transcriptCtrl.clear()),
                                  )
                                : null,
                            enabledBorder: OutlineInputBorder(
                              borderRadius: BorderRadius.circular(14),
                              borderSide: const BorderSide(color: Color(0xFFCBB59D)),
                            ),
                            focusedBorder: OutlineInputBorder(
                              borderRadius: BorderRadius.circular(14),
                              borderSide: const BorderSide(color: Color(0xFF5C3422), width: 1.5),
                            ),
                          ),
                          onChanged: (_) => setState(() {}),
                        ),

                        const SizedBox(height: 16),

                        // Giant Send Button
                        SizedBox(
                          width: double.infinity,
                          child: ElevatedButton.icon(
                            onPressed: _isSending ? null : _sendAlert,
                            icon: _isSending
                                ? const SizedBox(
                                    width: 16,
                                    height: 16,
                                    child: CircularProgressIndicator(
                                      strokeWidth: 2,
                                      color: Color(0xFFFFFDF9),
                                    ),
                                  )
                                : const Icon(Icons.send_rounded, size: 18),
                            label: Text(
                              _isSending ? 'Sending & Optimizing...' : 'Send Emergency Alert',
                              style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w800),
                            ),
                            style: ElevatedButton.styleFrom(
                              backgroundColor: const Color(0xFF362017),
                              foregroundColor: const Color(0xFFFFFDF9),
                              padding: const EdgeInsets.symmetric(vertical: 15),
                              shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
                            ),
                          ),
                        ),
                      ],
                    ),
                  ),

                  if (_errorMsg != null) ...[
                    const SizedBox(height: 12),
                    Container(
                      padding: const EdgeInsets.all(12),
                      decoration: BoxDecoration(
                        color: const Color(0xFFEFE3D3),
                        borderRadius: BorderRadius.circular(12),
                        border: Border.all(color: const Color(0xFF5C3422)),
                      ),
                      child: Text(
                        _errorMsg!,
                        style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: Color(0xFF2B1810)),
                      ),
                    ),
                  ],

                  // Live Status Receipt synced from Control Room
                  if (_trackedIncidentId != null) ...[
                    const SizedBox(height: 14),
                    Container(
                      padding: const EdgeInsets.all(16),
                      decoration: BoxDecoration(
                        color: const Color(0xFFFFFDF9),
                        borderRadius: BorderRadius.circular(18),
                        border: Border.all(color: const Color(0xFF8B4D2B), width: 1.5),
                      ),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          const Row(
                            children: [
                              Icon(Icons.check_circle, size: 18, color: Color(0xFF362017)),
                              SizedBox(width: 6),
                              Text(
                                'CONNECTED TO AP-108 COMMAND',
                                style: TextStyle(
                                  fontSize: 11,
                                  fontWeight: FontWeight.w800,
                                  letterSpacing: 0.8,
                                  color: Color(0xFF5C3422),
                                ),
                              ),
                            ],
                          ),
                          const SizedBox(height: 8),
                          if (_trackedTitle != null)
                            Text(
                              _trackedTitle!,
                              style: const TextStyle(
                                fontSize: 14,
                                fontWeight: FontWeight.w800,
                                color: Color(0xFF2B1810),
                              ),
                            ),
                          if (_trackedZone != null) ...[
                            const SizedBox(height: 3),
                            Text(
                              'Zone: $_trackedZone',
                              style: const TextStyle(fontSize: 12, color: Color(0xFF5D4037)),
                            ),
                          ],
                          if (_vulnerableReason != null) ...[
                            const SizedBox(height: 4),
                            Text(
                              'Sensitive site: $_vulnerableReason',
                              style: const TextStyle(
                                fontSize: 11,
                                fontWeight: FontWeight.w600,
                                color: Color(0xFF6D3B1E),
                              ),
                            ),
                          ],
                          const SizedBox(height: 10),
                          Container(
                            width: double.infinity,
                            padding: const EdgeInsets.all(12),
                            decoration: BoxDecoration(
                              color: const Color(0xFFF5EDE2),
                              borderRadius: BorderRadius.circular(12),
                              border: Border.all(color: const Color(0xFFCBB59D)),
                            ),
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                Text(
                                  _dispatchStage,
                                  style: const TextStyle(
                                    fontSize: 13,
                                    fontWeight: FontWeight.w800,
                                    color: Color(0xFF2B1810),
                                  ),
                                ),
                                if (_assignedUnits.isNotEmpty) ...[
                                  const SizedBox(height: 4),
                                  Text(
                                    _assignedUnits.join(', '),
                                    style: const TextStyle(
                                      fontSize: 12,
                                      fontWeight: FontWeight.w600,
                                      color: Color(0xFF4E2E20),
                                    ),
                                  ),
                                ],
                              ],
                            ),
                          ),
                        ],
                      ),
                    ),
                  ],
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}
