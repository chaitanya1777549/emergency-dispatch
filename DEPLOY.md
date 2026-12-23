# Deployment Guide (Vercel Frontend + Docker Backend + GitHub)

## Important Architecture Note
- **Frontend (`frontend/`) → Deploy on Vercel:** React + Vite SPA (`vercel.json` handles `/`, `/intake`, `/sos` rewrites).
- **Backend (`backend/`) → Deploy via Docker (Render / Railway / Fly.io):** Cannot run inside Vercel Serverless Functions because OR-Tools + SciPy + NumPy + the 20 MB OSM `.pkl` graph + stateful `/ws/live` WebSockets require a persistent container.

---

## Step 1: Deploy Backend on Render (2 Minutes from GitHub)
1. Push this repo to GitHub (`main` branch).
2. In Render → **New + → Blueprint** (or **Web Service** using [`render.yaml`](render.yaml) / [`Dockerfile`](Dockerfile)).
3. Add environment variables:
   - `GROQ_API_KEY`
   - `GEMINI_API_KEY`
   - `DATABASE_URL` *(Supabase Session Pooler URI with `?sslmode=require`)*
4. Copy your live Render HTTPS URL (e.g., `https://ap108-emergency-backend.onrender.com`).

---

## Step 2: Deploy Frontend on Vercel
1. Inside `frontend/`, run:
   ```powershell
   vercel env add VITE_API_BASE_URL production
   # paste your Render HTTPS URL (or Cloudflare tunnel URL)
   vercel --prod
   ```
2. Alternatively, open your Vercel URL (`https://....vercel.app`) directly and paste your Render or `cloudflared` HTTPS backend URL right into the connection box (saved automatically in browser storage).
