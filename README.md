# Video Localizer API

A maintainable FastAPI starter project that accepts **video files only** and produces localized subtitle files.

## Processing flow

1. Upload a video file.
2. Validate it with `ffprobe` and inspect its embedded subtitle streams.
3. Extract the full audio track with FFmpeg and use Demucs to create `vocals.wav` and `no_vocals.wav`.
4. If a usable text subtitle stream exists, extract it to `source.srt`.
5. If no usable embedded text subtitle exists, transcribe `vocals.wav` with **Gemini** to create `source.srt`.
6. Localize subtitle dialogue using Gemini, preserving subtitle IDs and timestamps.
7. Save subtitle files and audio stems, and store the annotated dialogue record in MongoDB.

> Bitmap subtitle tracks (for example, PGS/DVD subtitles) are not text. If FFmpeg cannot convert one to SRT, the service falls back to Gemini transcription.

Uploads are limited to **15 minutes of video duration** (exactly 15 minutes is allowed) and `MAX_UPLOAD_SIZE_MB` in file size. The duration limit is checked from `ffprobe` metadata before subtitle processing.

## Folder responsibilities

```text
video_localizer_api/
├── app/
│   ├── api/
│   │   ├── dependencies.py       # Composition root and shared API dependencies
│   │   └── routes/               # HTTP endpoints grouped by resource
│   ├── core/                     # App configuration and logging
│   ├── features/
│   │   ├── languages/
│   │   │   └── service.py        # ElevenLabs language discovery
│   │   └── videos/
│   │       ├── pipeline.py       # Coordinates video subtitle processing
│   │       ├── audio_separation.py # FFmpeg extraction and Demucs stems
│   │       ├── inspection.py     # ffprobe validation and stream discovery
│   │       ├── subtitle_extraction.py # Embedded subtitle extraction
│   │       ├── transcription.py  # Gemini transcription for extracted audio
│   │       ├── localization.py   # Gemini subtitle localization
│   │       ├── records.py        # Pydantic MongoDB dialogue record schemas
│   │       └── schemas.py        # Video feature request/response models
│   ├── infrastructure/
│   │   ├── database/             # MongoDB persistence adapter
│   │   └── storage/              # File system storage adapter
│   ├── shared/
│   │   └── subtitles/            # Reusable SRT format helpers
│   └── main.py                   # FastAPI application factory and router mounting
├── tests/
│   └── test_srt_utils.py
├── storage/                      # Created automatically; ignored by Git
├── .env.example
├── .gitignore
└── pyproject.toml
```

## Requirements

- Python 3.11+
- `uv`
- FFmpeg **and** FFprobe installed and available on PATH
- Gemini API key for audio transcription and subtitle localization
- MongoDB instance (default: `mongodb://localhost:27017`)
- Demucs and its PyTorch dependencies (installed with `uv sync`)
- Internet access for Gemini transcription and localization requests

Check FFmpeg:

```powershell
ffmpeg -version
ffprobe -version
```

## Setup with uv

```powershell
uv sync
Copy-Item .env.example .env
```

Edit `.env` and set `GEMINI_API_KEY` for Gemini transcription and localization.

Run the API:

```powershell
uv run uvicorn app.main:app --reload
```

Open Swagger UI:

```text
http://127.0.0.1:8000/docs
```

## ElevenLabs languages API

Set `ELEVENLABS_API_KEY` in `.env`, then call `GET /api/v1/languages`. The service
fetches the models available to that API key from ElevenLabs, combines their
supported languages, and returns each language once with the model IDs that
support it.

Example response:

```json
{
  "languages": [
    {"code": "en", "name": "English", "model_ids": ["eleven_multilingual_v2"]}
  ],
  "count": 1
}
```

An unset key returns HTTP 503. ElevenLabs API/network failures return HTTP 502.

## Upload API

`POST /api/v1/videos/upload`

The endpoint saves the uploaded video, queues processing as a FastAPI background
task, and returns HTTP `202 Accepted` with a `video_id`. Transcription, vocal
separation, localization, and MongoDB completion continue after the response.
Subscribe to the progress WebSocket using the same `video_id`.

Multipart form fields:

| Field | Required | Example |
|---|---|---|
| `video` | Yes | `sample.mp4` |
| `project_name` | Yes | `Series Episode 1` |
| `target_language` | Yes | `Tamil` |
| `source_language` | No | `Auto detect` (default) or `Hindi` |
| `subtitle_file` | No | `captions.srt`; when supplied, Gemini skips audio transcription and analyzes the SRT |
| `speaking_style` | No | `Local` (default, AI localizes) or `Pure` (keeps source subtitles unchanged) |
| `video_id` | No | Client-generated UUID used to subscribe to progress before upload |
| `project_id` | No | Reuse the project UUID returned by an earlier upload; omitted on the first upload |

Example with curl:

```bash
curl -X POST "http://127.0.0.1:8000/api/v1/videos/upload" \
  -F "video=@sample.mp4" \
  -F "project_name=Series Episode 1" \
  -F "source_language=Auto detect" \
  -F "target_language=Tamil" \
  -F "speaking_style=Local" \
  -F "subtitle_file=@captions.srt"
```

Example response:

```json
{
  "video_id": "generated-uuid",
  "status": "queued",
  "stage": "queued",
  "progress": 10,
  "message": "Upload saved; processing has been queued. Follow progress on the WebSocket.",
  "project_name": "Series Episode 1",
  "project_id": "generated-project-uuid",
  "subtitle_source": null,
  "detected_language": null,
  "source_language": "Auto detect",
  "target_language": "Tamil",
  "speaking_style": "Local",
  "source_srt_url": "/media/results/generated-uuid/source.srt",
  "localized_srt_url": "/media/results/generated-uuid/localized.srt",
  "subtitle_count": null,
  "vocals_file": "vocals.wav",
  "vocals_url": "/media/results/generated-uuid/vocals.wav",
  "no_vocals_file": "no_vocals.wav",
  "no_vocals_url": "/media/results/generated-uuid/no_vocals.wav"
}
```

The initial response is queued; the completed subtitle source, detected language,
and subtitle count are saved in MongoDB when processing finishes. The response
includes expected URLs and filenames for `vocals.wav` and `no_vocals.wav`.

### Live progress

Progress events are stored in MongoDB and streamed over WebSocket at
`/api/v1/videos/ws/{video_id}`. Generate a UUID in the client, connect to the
WebSocket, then send that same UUID as the `video_id` form field with the upload.

## ElevenLabs voices

- `GET /api/v1/voices` lists the configured ElevenLabs account's voices, including `voice_id`, `name`, `preview_url`, category, and labels.
- `POST /api/v1/projects/{project_id}/voices` accepts `{"voice_id": "..."}`, fetches the voice details from ElevenLabs, and saves it as a recently used voice for that project.
- `GET /api/v1/projects/{project_id}/voices/recent?limit=10` returns the latest selected voices for the project. At most 10 voice choices are retained.

The first video upload creates a project and returns its stable `project_id`. Pass that ID with later uploads and voice API calls; uploading with the same name but without the ID creates a separate project. Recent voice choices are stored in the MongoDB `projects` collection under `recent_used_voices`; existing name-keyed project records are assigned IDs on repository startup.
Events include the stage, percentage, status, and a short message. Events remain
available in the MongoDB document if the socket connects after processing starts.

### MongoDB record

Each video is stored in the `transcriptions` collection in the `video_dubber`
database by default. Set `MONGODB_URI`, `MONGODB_DATABASE`, and
`MONGODB_COLLECTION` in `.env` to point to another deployment. The completed
document contains the dialogue fields shown in the supplied sample, including
speaker profiles, source and translated text, timing, emotion and delivery
labels, TTS text, plus the video, `vocals.wav`, and `no_vocals.wav` filenames.

Pydantic Logfire receives progress and FastAPI telemetry when `LOGFIRE_TOKEN` is
configured. Console logs continue to work without a token.

## Important implementation notes

- Video processing runs in the FastAPI process as a background task. For deployments that need work to survive application restarts or run across multiple workers, replace FastAPI `BackgroundTasks` with a durable queue such as Celery/RQ/Arq.
- Demucs uses the configured `DEMUCS_MODEL` (default `htdemucs`) to create vocal and accompaniment stems. The first run may download model weights and Demucs can be compute-intensive.
- Gemini transcribes `vocals.wav` in two-minute chunks and estimates word-level timing in its response. Dialogue is split at estimated word gaps of 0.4 seconds or more. The configured `GEMINI_MODEL` is used for both transcription and localization.
- The service chooses the first embedded subtitle track that FFmpeg can convert to SRT. If your videos contain multiple subtitle languages and you need a specific source track, add a source-language selection field and select the matching stream tag.
- Gemini handles audio transcription and subtitle localization. Audio chunks are uploaded temporarily to the Gemini Files API and deleted after each transcription request.
- MongoDB stores job metadata in `transcriptions`, dialogue rows in `transcriptions_dialogues`, and progress events in `transcriptions_progress` (collection names use the configured `MONGODB_COLLECTION` prefix). Existing embedded dialogue and progress arrays are migrated to the separate collections on repository startup. Media files themselves stay under `storage/results/{video_id}`.
- In `Local` mode Gemini localizes subtitles into the target language using natural spoken phrasing. In `Pure` mode, localized output is a copy of the source subtitles.
- The generated SRT keeps original subtitle sequence IDs and timestamps. It does not retime subtitles to match the length of the translated dialogue.
- Upload validation checks extension, actual video stream, and configured file size. This is a starter implementation; add authentication, rate limits, virus scanning, quotas, and persistent job tracking before public deployment.


## Library choices

- **FastAPI**: HTTP API and multipart upload handling.
- **Pydantic Settings**: typed environment configuration loaded from `.env`.
- **Pydantic SecretStr**: keeps the Gemini API key represented as a secret setting.
- **Pydantic AI**: typed Gemini agent and validated structured subtitle-translation output.
- **Google Gen AI SDK**: Gemini audio transcription and structured timestamped results.
- **Demucs**: vocal and accompaniment source separation.
- **PyMongo**: video progress and annotated transcription persistence.
- **Pydantic Logfire**: structured processing progress and FastAPI telemetry.
- **FFmpeg / FFprobe**: video validation and embedded subtitle extraction.
- **srt**: parsing and composing SubRip subtitle files.

The localization agent uses Pydantic AI's Google provider (`GoogleModel` + `GoogleProvider`) and a Pydantic output schema. It validates that every input subtitle ID is returned exactly once before writing the localized SRT. Transcription uses the Google Gen AI SDK with a structured response schema.
#   v o x i f y  
 
