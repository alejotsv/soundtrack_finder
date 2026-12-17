# 🎵 Soundtrack Finder 🎬
An AI-powered web application that identifies songs and finds the movies and TV shows where they were featured.

## 🚀 Features
✅ **Live Audio Recognition** – Uses ACRCloud API to identify songs from recorded audio.  
✅ **AI-Powered Search** – Utilizes Claude (via Amazon Bedrock) to find where the song was used in movies & TV shows.  
✅ **Google-Enhanced Accuracy** – Integrates Google Search API to improve results (currently disabled, see below).  
✅ **Structured Results** – Displays movies (title & year) and TV shows (title, season, episode, year).  
✅ **Fully Web-Based** – No need to install anything, just visit the website!  

## 🌍 Live Demo
🔗 **Try it out:** [Soundtrack Finder](https://soundtrack-finder-v1wk.onrender.com/)

## How it works

1. The browser records about 10 seconds of audio and sends it to the backend (`POST /recognize-song`).
2. The backend identifies the song with ACRCloud. The ACRCloud credentials stay on the server.
3. The browser sends the song title and artist to `POST /find-that-soundtrack`.
4. The backend asks Claude where the song was used, runs a Google Custom Search, and asks Claude to merge both into one list (skipped when Google returns nothing).

**The Google step (search and merge) is currently commented out.** Google closed the Custom Search JSON API to new projects in January 2026 and shuts it down for everyone on January 1, 2027; this project already gets a 403. Results come from Claude alone until the search is replaced with another web search service. The code is kept in `ai_find_song_usage()` in `back-end/app.py`.

When enabled, if the Google search fails, the backend logs the error and continues with the AI-only results. The response's `google_results` field shows how many Google results were used (0 means the search failed or found nothing).

## Model

Both AI calls use Claude Haiku 4.5 on Amazon Bedrock (`us-east-1`), set in `CLAUDE_MODEL_ID` in `back-end/app.py`. It's the cheapest Claude model this AWS account can call. If AWS retires it, change that one constant.

## Hosting and deployment

Both parts run on Render, deployed from this repo's `main` branch:

| Part | Render service type | URL |
|---|---|---|
| Frontend (React + Vite + Mantine), in `front-end/` | Static site | https://soundtrack-finder-v1wk.onrender.com |
| Backend (Flask on gunicorn), in `back-end/` | Web service | https://soundtrack-finder.onrender.com |

The build and start commands live in Render's dashboard, not in this repo (Render ignores the `Procfile`). The backend's start command is presumably `gunicorn app:app` with `back-end/` as the root directory. The backend is on the free tier, so the first request after it sleeps takes about 30 seconds.

Error details are written to the backend's logs in Render; visitors only see a generic message.

## Environment variables

Backend (set in the Render web service):

| Variable | Purpose |
|---|---|
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` | Amazon Bedrock (the IAM user needs Bedrock invoke access) |
| `GOOGLE_CSE_API_KEY`, `GOOGLE_CSE_ID` | Google Custom Search |
| `ACR_CLOUD_ACCESS_KEY`, `ACR_CLOUD_ACCESS_SECRET`, `ACR_CLOUD_HOST` | ACRCloud song recognition |
| `FLASK_ENV` | Set to `development` locally to allow CORS from `http://localhost:5173` |

The backend logs a warning at startup for each variable that's missing.

Frontend (set in the Render static site, read at build time):

| Variable | Purpose |
|---|---|
| `VITE_API_URL` | Backend URL (defaults to the live backend) |

The frontend needs no secrets. Anything prefixed with `VITE_` is built into the public JavaScript, so never put keys there.

## Run locally

Backend:

```bash
cd back-end
pip install -r requirements.txt
# create back-end/.env with the backend variables above, plus FLASK_ENV=development
python app.py   # http://localhost:5000
```

Frontend:

```bash
cd front-end
npm install
VITE_API_URL=http://localhost:5000 npm run dev   # http://localhost:5173
```

---

### **🌟 Show Some Love!**
If you like this project, give it a ⭐ on [GitHub](https://github.com/alejotsv/soundtrack_finder)!
