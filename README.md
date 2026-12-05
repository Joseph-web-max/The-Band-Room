# Local AI separation backend

See the root `README.md` for setup. This backend accepts one audio/video file at `/api/separate`, uses FFmpeg to decode its soundtrack, then uses Demucs `htdemucs_6s` to generate six WAV stems. Results are served from `/files/` to the browser mixer.

API:
- `GET /api/health`
- `POST /api/separate` with multipart field `file`

The service binds to `0.0.0.0:8000` when started with the included scripts. If you expose it to a network, do so only on a trusted network; this starter service has no authentication.
