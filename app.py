import os
import re
import uuid
import hmac
import secrets
import threading
import traceback
from pathlib import Path
from datetime import datetime, timezone
from functools import wraps

import instaloader
import requests
from flask import Flask, abort, flash, redirect, render_template, request, send_file, session, url_for
from werkzeug.utils import secure_filename

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("DATA_DIR", BASE_DIR / "data")).resolve()
DOWNLOAD_DIR = DATA_DIR / "downloads"
SESSION_DIR = DATA_DIR / "sessions"
for folder in (DATA_DIR, DOWNLOAD_DIR, SESSION_DIR):
    folder.mkdir(parents=True, exist_ok=True)

APP_PASSWORD = os.environ.get("APP_PASSWORD", "")
SECRET_KEY = os.environ.get("SECRET_KEY", "")
if not APP_PASSWORD or len(APP_PASSWORD) < 14:
    raise RuntimeError("Set APP_PASSWORD to a strong password of at least 14 characters.")
if not SECRET_KEY or len(SECRET_KEY) < 32:
    raise RuntimeError("Set SECRET_KEY to a random value of at least 32 characters.")

app = Flask(__name__)
app.config.update(SECRET_KEY=SECRET_KEY, MAX_CONTENT_LENGTH=2 * 1024 * 1024, SESSION_COOKIE_HTTPONLY=True,
                  SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "0") == "1",
                  PERMANENT_SESSION_LIFETIME=__import__("datetime").timedelta(hours=12))

jobs = {}
jobs_lock = threading.Lock()


def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


@app.context_processor
def inject_csrf():
    return {"csrf_token": csrf_token}


@app.before_request
def protect_post():
    if request.method == "POST":
        supplied = request.form.get("csrf_token", "")
        expected = session.get("csrf", "")
        if not expected or not hmac.compare_digest(supplied, expected):
            abort(400, "Invalid or expired form token. Refresh and try again.")


def login_required(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if not session.get("authenticated"):
            return redirect(url_for("login", next=request.path))
        return fn(*args, **kwargs)
    return wrapped


def clean_username(value):
    value = value.strip().lstrip("@").lower()
    if not re.fullmatch(r"[a-z0-9._]{1,30}", value):
        raise ValueError("Enter a valid Instagram username (letters, numbers, dots and underscores).")
    return value


def has_instagram_session():
    return any(p.is_file() and p.name.startswith("instaloader-") for p in SESSION_DIR.iterdir())


def make_loader():
    loader = instaloader.Instaloader(dirname_pattern="{target}", filename_pattern="{date_utc}_UTC",
                                     download_comments=False, save_metadata=False, compress_json=False,
                                     post_metadata_txt_pattern="")
    session_files = sorted(SESSION_DIR.glob("instaloader-*"))
    if session_files:
        session_file = session_files[0]
        username = session_file.name.removeprefix("instaloader-")
        try:
            loader.load_session_from_file(username, str(session_file))
        except Exception as exc:
            raise RuntimeError("The saved Instagram session could not be loaded. Import a fresh session file.") from exc
    return loader


def update_job(job_id, **values):
    with jobs_lock:
        if job_id in jobs:
            jobs[job_id].update(values)
            jobs[job_id]["updated_at"] = datetime.now(timezone.utc).isoformat()


def run_download(job_id, username, kind, limit):
    target = DOWNLOAD_DIR / username
    target.mkdir(parents=True, exist_ok=True)
    update_job(job_id, status="running", message="Connecting to Instagram…")
    try:
        loader = make_loader()
        if kind == "profile_picture":
            profile = instaloader.Profile.from_username(loader.context, username)
            response = requests.get(profile.profile_pic_url, timeout=30, headers={"User-Agent": "Mozilla/5.0"})
            response.raise_for_status()
            folder = target / "profile_picture"
            folder.mkdir(parents=True, exist_ok=True)
            (folder / f"{username}.jpg").write_bytes(response.content)
            count = 1
        elif kind == "stories":
            if not loader.context.is_logged_in:
                raise RuntimeError("Stories require an authenticated Instagram session. Import your session file in Settings.")
            profile = instaloader.Profile.from_username(loader.context, username)
            loader.download_stories(userids=[profile.userid], filename_target=str(target / "stories"))
            count = 1
        elif kind == "highlights":
            if not loader.context.is_logged_in:
                raise RuntimeError("Highlights require an authenticated Instagram session. Import your session file in Settings.")
            profile = instaloader.Profile.from_username(loader.context, username)
            count = 0
            for highlight in profile.get_highlights():
                highlight_target = target / "highlights" / secure_filename(highlight.title or "highlight")
                for item in highlight.get_items():
                    loader.download_storyitem(item, target=str(highlight_target))
                    count += 1
        else:
            profile = instaloader.Profile.from_username(loader.context, username)
            posts = profile.get_posts()
            count = 0
            checked = 0
            for post in posts:
                if limit and checked >= limit:
                    break
                checked += 1
                if kind == "reels" and not post.is_video:
                    continue
                loader.download_post(post, target=str(target / ("reels" if kind == "reels" else "posts")))
                count += 1
                update_job(job_id, progress=min(95, 5 + count * 3), message=f"Downloaded {count} item(s)…")
        update_job(job_id, status="completed", progress=100, count=count, message=f"Finished. {count} item(s) downloaded.")
    except Exception as exc:
        update_job(job_id, status="failed", message=str(exc)[:500])


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        password = request.form.get("password", "")
        if hmac.compare_digest(password, APP_PASSWORD):
            session.clear()
            session["authenticated"] = True
            session["csrf"] = secrets.token_urlsafe(32)
            session.permanent = True
            return redirect(request.args.get("next") or url_for("dashboard"))
        flash("Incorrect password.", "error")
    return render_template("login.html")


@app.post("/logout")
@login_required
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.get("/")
@login_required
def dashboard():
    with jobs_lock:
        recent = sorted(jobs.values(), key=lambda j: j.get("created_at", ""), reverse=True)[:8]
    file_count = sum(1 for p in DOWNLOAD_DIR.rglob("*") if p.is_file())
    return render_template("dashboard.html", jobs=recent, file_count=file_count, session_ready=has_instagram_session())


@app.post("/download")
@login_required
def start_download():
    try:
        username = clean_username(request.form.get("username", ""))
        kind = request.form.get("kind", "posts")
        if kind not in {"posts", "reels", "profile_picture", "stories", "highlights"}:
            raise ValueError("Choose a valid download type.")
        try:
            limit = max(0, min(500, int(request.form.get("limit", "20"))))
        except ValueError:
            raise ValueError("Post limit must be a number from 0 to 500.")
        if kind in {"stories", "highlights"} and not has_instagram_session():
            raise ValueError("Stories and highlights need an imported Instagram session. Open Settings first.")
        job_id = uuid.uuid4().hex[:12]
        created = datetime.now(timezone.utc).isoformat()
        with jobs_lock:
            jobs[job_id] = {"id": job_id, "username": username, "kind": kind, "status": "queued", "progress": 0,
                            "message": "Waiting to start…", "count": 0, "created_at": created, "updated_at": created}
        threading.Thread(target=run_download, args=(job_id, username, kind, limit), daemon=True).start()
        flash(f"Download queued for @{username}.", "success")
    except Exception as exc:
        flash(str(exc), "error")
    return redirect(url_for("dashboard"))


@app.get("/api/jobs")
@login_required
def api_jobs():
    with jobs_lock:
        return {"jobs": sorted(jobs.values(), key=lambda j: j.get("created_at", ""), reverse=True)[:30]}


@app.get("/files")
@login_required
def files():
    items = []
    for path in sorted(DOWNLOAD_DIR.rglob("*"), key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True):
        if path.is_file():
            rel = path.relative_to(DOWNLOAD_DIR).as_posix()
            items.append({"name": path.name, "path": rel, "size": path.stat().st_size})
    return render_template("files.html", files=items[:500])


@app.get("/files/<path:relpath>")
@login_required
def get_file(relpath):
    candidate = (DOWNLOAD_DIR / relpath).resolve()
    if DOWNLOAD_DIR not in candidate.parents or not candidate.is_file():
        abort(404)
    return send_file(candidate, as_attachment=True, download_name=candidate.name)


@app.route("/settings", methods=["GET", "POST"])
@login_required
def settings():
    if request.method == "POST":
        uploaded = request.files.get("session_file")
        if not uploaded or not uploaded.filename:
            flash("Choose an Instaloader session file first.", "error")
        else:
            name = secure_filename(uploaded.filename)
            if not name.startswith("instaloader-") or len(name) <= len("instaloader-"):
                flash("Session filename must be in Instaloader format: instaloader-USERNAME.", "error")
            else:
                for old in SESSION_DIR.glob("instaloader-*"):
                    old.unlink(missing_ok=True)
                dest = SESSION_DIR / name
                uploaded.save(dest)
                try:
                    loader = make_loader()
                    if not loader.context.is_logged_in:
                        raise RuntimeError("Session file did not authenticate.")
                    flash("Instagram session imported successfully.", "success")
                except Exception as exc:
                    dest.unlink(missing_ok=True)
                    flash(f"Session validation failed: {str(exc)[:200]}", "error")
        return redirect(url_for("settings"))
    return render_template("settings.html", session_ready=has_instagram_session())


@app.post("/settings/session/delete")
@login_required
def delete_session():
    for path in SESSION_DIR.glob("instaloader-*"):
        path.unlink(missing_ok=True)
    flash("Instagram session removed from this server.", "success")
    return redirect(url_for("settings"))


@app.get("/health")
def health():
    return {"status": "ok"}


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", "8000")), debug=False)
