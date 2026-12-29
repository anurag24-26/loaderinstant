# InstaLoader Web

A private, self-hosted web interface for Instaloader. It is designed for one owner and binds to `127.0.0.1` by default so it is not directly exposed to the public internet.

## Features

- Password-protected dashboard with CSRF-protected forms.
- Download a profile's posts/videos, video posts (reels-style), profile picture, stories and highlights.
- Background download jobs and an activity list.
- Private file library with authenticated downloads.
- Optional Instaloader session import for stories/highlights.
- Docker deployment with persistent `./data` storage.

## Requirements

- A Linux VPS with Docker Engine and the Docker Compose plugin.
- SSH access to the VPS.

## Deploy on the VPS

```bash
# Copy this project folder to your VPS, then enter it.
cp .env.example .env
nano .env
```

Set `APP_PASSWORD` to a unique password of at least 14 characters. Set `SECRET_KEY` to a random value of at least 32 characters. For example, generate a secret with:

```bash
openssl rand -hex 32
```

Give the container user permission to persist downloads and session files, then start the app:

```bash
sudo chown -R 10001:10001 data
docker compose up -d --build
docker compose logs -f
```

The app listens only on the VPS loopback interface at `127.0.0.1:8000`.

## Open it privately from your computer

On your own computer, create an SSH tunnel:

```bash
ssh -L 8000:127.0.0.1:8000 YOUR_VPS_USER@YOUR_VPS_IP
```

Keep that terminal open, then visit:

```text
http://127.0.0.1:8000
```

Sign in using the `APP_PASSWORD` from the VPS `.env` file. This means the app's port does not need to be exposed to the public internet.

For phone access or always-on private access, install Tailscale on both the VPS and your device and use a private Tailscale-only reverse proxy/bind configuration. Do not simply change the port mapping to `0.0.0.0:8000` on an internet-facing VPS.

## Instagram session for stories/highlights

The app does not ask for or store your Instagram password. If you need stories/highlights:

1. On your own trusted computer, install Instaloader: `python -m pip install instaloader==4.16.2`.
2. Create a session interactively: `instaloader -l YOUR_INSTAGRAM_USERNAME` and complete any challenge prompts. Do not share your password or session file.
3. Locate the session file in Instaloader's config directory. The filename is typically `session-YOUR_INSTAGRAM_USERNAME` (the CLI-generated file may need to be renamed to `instaloader-YOUR_INSTAGRAM_USERNAME` for this app's upload convention). The uploaded file must be a valid Instaloader session file; the app validates it on import.
4. Open Settings and upload the session file. Treat it like a password: anyone with it may be able to access your Instagram session.

If session creation produces a file named `session-USERNAME`, rename a copy to `instaloader-USERNAME` before upload. The contents must remain unchanged.

## Notes and limitations

- Instaloader is an independent, unofficial tool and is not affiliated with Instagram/Meta.
- Instagram may rate-limit or block automated requests. Keep download volumes modest and respect platform rules and content rights.
- `Reels / video posts` filters video posts; Instagram does not expose a guaranteed, stable public distinction between every reel and every other video through Instaloader's basic post interface.
- Job state is kept in application memory and is reset when the container restarts. Downloaded files persist in `./data/downloads`.
- This single-process setup is intentional because jobs are held in memory. Do not increase Gunicorn worker count without moving the job queue/state to a shared backend.
- Do not expose this app publicly without HTTPS, strong access controls, secure cookies and appropriate hardening.

## Local development

```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\\Scripts\\activate
pip install -r requirements.txt
cp .env.example .env
# Export environment variables from .env using your shell, then:
python app.py
```

## Backup

Back up the `data/` directory securely. It contains downloaded media and potentially an Instagram session file. Restrict its permissions and encrypt backups.
