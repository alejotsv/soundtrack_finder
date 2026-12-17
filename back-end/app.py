import base64
import hashlib
import hmac
import json
import logging
import os
import time

import anthropic
import boto3
import requests
from dotenv import load_dotenv
from flask import Flask, request, jsonify
from flask_cors import CORS
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

# Load environment variables from .env
load_dotenv()
GOOGLE_CSE_API_KEY = os.getenv("GOOGLE_CSE_API_KEY")
GOOGLE_CSE_ID = os.getenv("GOOGLE_CSE_ID")
ACR_CLOUD_ACCESS_KEY = os.getenv("ACR_CLOUD_ACCESS_KEY")
ACR_CLOUD_ACCESS_SECRET = os.getenv("ACR_CLOUD_ACCESS_SECRET")
ACR_CLOUD_HOST = os.getenv("ACR_CLOUD_HOST")

# Claude Haiku 4.5 on Amazon Bedrock: the cheapest Claude model this AWS account can call.
BEDROCK_REGION = "us-east-1"
CLAUDE_MODEL_ID = "us.anthropic.claude-haiku-4-5-20251001-v1:0"
bedrock = boto3.client("bedrock-runtime", region_name=BEDROCK_REGION)

# Web search runs on Anthropic's API (Claude's web search tool isn't available on Bedrock).
# Reads ANTHROPIC_API_KEY. Web search costs $10 per 1,000 searches plus tokens.
WEB_SEARCH_MODEL = "claude-haiku-5-5"
WEB_SEARCH_MAX_USES = 3
anthropic_client = anthropic.Anthropic()

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("soundtrack_finder")

for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "ANTHROPIC_API_KEY",
             "ACR_CLOUD_ACCESS_KEY", "ACR_CLOUD_ACCESS_SECRET", "ACR_CLOUD_HOST"):
    if not os.getenv(name):
        logger.warning("Environment variable %s is not set", name)

app = Flask(__name__)
# Recorded clips are about 10 seconds of audio; reject anything far larger.
app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024

if os.getenv("FLASK_ENV") == "development":
    CORS(app, resources={r"/*": {"origins": "http://localhost:5173"}})
else:
    CORS(app, resources={r"/*": {"origins": "https://soundtrack-finder-v1wk.onrender.com"}})


def google_search(query):
    """Uses Google Custom Search Engine (CSE) to find relevant links.

    Returns an empty list on failure so the AI-only results are still used,
    but logs the full error so the failure shows up in the server logs.
    """
    try:
        service = build("customsearch", "v1", developerKey=GOOGLE_CSE_API_KEY)
        res = service.cse().list(q=query, cx=GOOGLE_CSE_ID, num=10).execute()
        return [item["snippet"] + " " + item["link"] for item in res.get("items", [])]
    except HttpError as e:
        # Log Google's reason only: the error's URL contains the API key.
        logger.error("Google search failed (HTTP %s: %s); continuing with AI-only results",
                     e.resp.status, e._get_reason())
        return []
    except Exception as e:
        logger.error("Google search failed (%s); continuing with AI-only results", type(e).__name__)
        return []


def ask_claude(prompt):
    """Sends one prompt to Claude on Bedrock and returns the reply text."""
    response = bedrock.invoke_model(
        modelId=CLAUDE_MODEL_ID,
        body=json.dumps({
            "anthropic_version": "bedrock-2023-05-31",
            "max_tokens": 2000,
            "temperature": 0.5,
            "messages": [{"role": "user", "content": prompt}],
        }),
        contentType="application/json",
        accept="application/json",
    )
    body = json.loads(response["body"].read())
    return "".join(block["text"] for block in body["content"] if block["type"] == "text")


def web_search_soundtrack(song_title, artist, ai_results):
    """Has Claude search the web to check and extend the AI-only list.

    Returns the final list and how many web searches were run.
    """
    prompt = (
        f"Find the movies and TV shows where the song '{song_title}' by {artist} was used in the soundtrack. "
        "Search the web (soundtrack sites such as Tunefind, IMDb and WhatSong are good sources). "
        "Here is a draft list from memory; keep entries the search confirms, fix wrong years or episodes, "
        "drop entries you can't confirm, and add placements you find:\n"
        f"{ai_results}\n\n"
        "Format the output strictly as follows:\n"
        "Movies:\nTitle (Year)\n\n"
        "TV Shows:\nTitle, SXXEXX (Year)\n"
        "DO NOT use numbers or any decorators (periods, dots, hyphens, etc.) at the beginning of each result. "
        "Respond with only the list, with no introduction, notes or closing remarks."
    )
    messages = [{"role": "user", "content": prompt}]
    tools = [{"type": "web_search_20260318", "name": "web_search", "max_uses": WEB_SEARCH_MAX_USES}]
    request = dict(
        model=WEB_SEARCH_MODEL,
        max_tokens=16000,
        output_config={"effort": "low"},
        tools=tools,
        messages=messages,
    )

    response = anthropic_client.messages.create(**request)

    # A long server-side search turn can pause; send it back unchanged so the server resumes.
    container_id = None
    for _ in range(5):
        if response.stop_reason != "pause_turn":
            break
        if getattr(response, "container", None):
            container_id = response.container.id
        messages.append({"role": "assistant", "content": response.content})
        extra = {"container": container_id} if container_id else {}
        response = anthropic_client.messages.create(**request, **extra)

    searches = response.usage.server_tool_use.web_search_requests if response.usage.server_tool_use else 0

    if response.stop_reason in ("pause_turn", "refusal"):
        logger.warning("Web search ended with stop_reason=%s; using the AI-only list", response.stop_reason)
        return ai_results, searches

    # Keep only the text written after the last search result (the final list),
    # not any narration Claude wrote before or between searches.
    blocks = response.content
    last_result = max((i for i, b in enumerate(blocks) if b.type == "web_search_tool_result"), default=-1)
    final_text = "".join(b.text for b in blocks[last_result + 1:] if b.type == "text").strip()

    return (final_text or ai_results), searches


def ai_find_song_usage(song_title, artist):
    """Uses AI first, then checks and extends the list with Claude's web search.

    Returns the final results and how many web searches were run.
    """
    logger.info("Searching for movies and TV shows featuring '%s' by %s", song_title, artist)

    # Step 1: AI-only search
    ai_prompt = (
        f"List all movies and TV shows where the song '{song_title}' by {artist} was used in the soundtrack. "
        "For movies, return the title and release year. "
        "For TV shows, return the title, season, and episode number (if available), along with the release year. "
        "Only include placements you are confident about. If you know of none, return just the two headings. "
        "Format the output strictly as follows:\n"
        "Movies:\nTitle (Year)\n"
        "TV Shows:\nTitle, SXXEXX (Year)"
        "DO NOT use numbers to order the list, at the beginning of each result"
        "DO NOT use any type of decorators (periods, dots, hyphens, etc.) at the beginning of each result\n"
        "Respond with only the list, with no introduction or closing remarks."
    )

    ai_results = ask_claude(ai_prompt)

    # Step 2: Check and extend the list with Claude's web search (Anthropic API).
    try:
        return web_search_soundtrack(song_title, artist, ai_results)
    except Exception as e:
        # Any failure (missing key, no credits, API error) falls back to the AI-only list.
        logger.error("Web search failed (%s: %s); using the AI-only list", type(e).__name__, str(e)[:300])
        return ai_results, 0

    # Google search is disabled and replaced by Claude's web search above: Google closed the
    # Custom Search JSON API to new projects in January 2026 and shuts it down for everyone on
    # January 1, 2027. Our project already gets 403 "This project does not have the access to
    # Custom Search JSON API" even with the API enabled. The old steps are kept below for
    # reference in case another search service is wanted later.

    # # Step 2: Perform Google Search
    # search_query = f"Where was the song '{song_title}' by {artist} used in movies and TV shows?"
    # search_results = google_search(search_query)
    # logger.info("Google search returned %d results", len(search_results))
    #
    # # Without Google results there is nothing to merge; use the AI-only list.
    # if not search_results:
    #     return ai_results, 0
    #
    # # Step 3: Merge AI and Google Search Data
    # merge_prompt = (
    #     f"Here are AI-generated results listing movies and TV shows where the song '{song_title}' by {artist} was used: \n"
    #     f"{ai_results}\n"
    #     "Below are additional search results from Google. Merge these with the AI-generated results, ensuring no duplicates. "
    #     "If the same title appears in both, keep the one with the most details. "
    #     "Ensure that all titles match actual soundtrack placements and are formatted consistently as follows:\n"
    #     "Movies:\nTitle (Year)\n"
    #     "TV Shows:\nTitle, SXXEXX (Year)\n"
    #     f"Google search results:\n{search_results}\n"
    #     "Respond with only the merged list, with no introduction or closing remarks."
    # )
    #
    # # Step 4: Return Merged AI Results
    # final_results = ask_claude(merge_prompt)
    #
    # return final_results, len(search_results)


def acr_identify(audio_bytes):
    """Identifies a recorded clip with ACRCloud. Returns {song_title, artist} or None."""
    http_method = "POST"
    http_uri = "/v1/identify"
    data_type = "audio"
    signature_version = "1"
    timestamp = str(int(time.time()))

    string_to_sign = "\n".join(
        [http_method, http_uri, ACR_CLOUD_ACCESS_KEY, data_type, signature_version, timestamp]
    )
    signature = base64.b64encode(
        hmac.new(ACR_CLOUD_ACCESS_SECRET.encode(), string_to_sign.encode(), hashlib.sha1).digest()
    ).decode()

    response = requests.post(
        f"https://{ACR_CLOUD_HOST}{http_uri}",
        data={
            "access_key": ACR_CLOUD_ACCESS_KEY,
            "data_type": data_type,
            "signature_version": signature_version,
            "signature": signature,
            "sample_bytes": str(len(audio_bytes)),
            "timestamp": timestamp,
        },
        files={"sample": ("audio.wav", audio_bytes, "audio/wav")},
        timeout=20,
    )
    result = response.json()

    music = (result.get("metadata") or {}).get("music") or []
    if not music:
        logger.info("ACRCloud found no match: %s", result.get("status"))
        return None

    first_match = music[0]
    title = (first_match.get("title") or "").replace('"', "")
    artists = first_match.get("artists") or [{}]
    return {
        "song_title": title or "Unknown Title",
        "artist": artists[0].get("name") or "Unknown Artist",
    }


@app.route('/recognize-song', methods=['POST'])
def recognize_song():
    """API endpoint that receives a recorded clip and identifies the song.

    Keeps the ACRCloud credentials on the server instead of in the browser.
    """
    try:
        sample = request.files.get("sample")
        if sample is None:
            return jsonify({"status": "error", "message": "Missing audio sample"}), 400

        song = acr_identify(sample.read())
        if song is None:
            return jsonify({"status": "not_found"})

        return jsonify({"status": "success", **song})

    except Exception:
        logger.exception("Song recognition failed")
        return jsonify({"status": "error", "message": "Song recognition failed. Please try again."}), 500


@app.route('/find-that-soundtrack', methods=['POST'])
def identify_song():
    """API endpoint to receive song title & artist and find soundtrack appearances."""
    try:
        data = request.get_json()
        song_title = data.get("song_title")
        artist = data.get("artist")

        if not song_title or not artist:
            return jsonify({"status": "error", "message": "Missing song_title or artist in request body"}), 400

        soundtrack_info, web_searches = ai_find_song_usage(song_title, artist)

        return jsonify({
            "status": "success",
            "song": song_title,
            "artist": artist,
            "soundtrack": soundtrack_info,
            "web_searches": web_searches,
        })

    except Exception:
        # Full details go to the server logs; visitors get a generic message.
        logger.exception("Soundtrack search failed")
        return jsonify({"status": "error", "message": "Something went wrong while searching. Please try again."}), 500


if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0", port=5000)
