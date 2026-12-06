# SERAPH Z SLIM

SERAPH Z SLIM is the renamed continuation of the Artificial Brain project. It uses the Qwen 2.5 1.5B model locally; GitHub Pages hosts only the responsive web interface.

## Architecture

- GitHub Pages: `https://mygame77.github.io/seraph-z-slim/`
- Local backend: `http://127.0.0.1:8765`
- Local model service: Ollama on desktop, or llama-server on Android/Termux at `http://127.0.0.1:8080`.
- The Pages interface connects only to localhost on the same device. No Cloudflare tunnel is used. Opening the Pages site on another device does not connect to a server running on a different device.

## Backend source

The Python backend and inference adapters are in `backend/`. Run the backend from that folder with Python 3.10 or newer. The model runtime must already be running and serving the configured Qwen 2.5 1.5B model.

## Privacy and files

Account databases, session data, chat history, memories, knowledge stores, logs, and model weights are local runtime data. They must not be committed to this public repository. The model file is intentionally excluded because it is large.

## Security

The backend binds to loopback only. It allows browser requests from this repository's GitHub Pages origin and uses per-session bearer tokens for the cross-origin static frontend. Keep the backend on the same device as the browser session; do not expose it on a public network.

## Android / Termux launcher

Clone this repository into the shared Documents folder as `Artificial-Brain-Android-ready`, place the model file at `models/qwen2.5-1.5b-instruct-q4_k_m.gguf`, and make sure Termux has Python, curl, and llama-server installed. Then run `bash backend/install-termux-on.sh` once. After that, the Termux command `on` starts the model server and local API at `127.0.0.1:8765`. Open the GitHub Pages URL on that same phone. No tunnel is used.

The launcher expects the backend source at `backend/` and the model in the sibling `models/` folder. It does not upload the model or any account data to GitHub.
