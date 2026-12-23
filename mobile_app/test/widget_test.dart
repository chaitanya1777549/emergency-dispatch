import 'package:flutter_test/flutter_test.dart';
import 'package:ap108_sos_app/main.dart';

void main() {
  testWidgets('Rakshak-108 Voice SOS app renders Speak and Send controls', (WidgetTester tester) async {
    await tester.pumpWidget(const Ap108SosApp());
    expect(find.text('Rakshak-108 Voice SOS'), findsOneWidget);
    expect(find.text('Send Emergency Alert'), findsOneWidget);
  });
}
