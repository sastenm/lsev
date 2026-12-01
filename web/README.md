# Web
 
FastAPI backend and browser frontend for creating, sending, and monitoring vehicle routes. Map files 
are cached offline and served to Leaflet on the frontend. 
 
The web app never sends steering or throttle commands. It sends routes and high-level commands (load, 
start, pause, resume, cancel) to the path following. 
 
## Run locally
 
Python packages are managed with [uv](https://docs.astral.sh/uv/). `pyproject.toml` lists the direct dependencies and `uv.lock` pins every package, so every machine gets the same versions.
 
```bash
# In WSL (Ubuntu 24.04), once
curl -LsSf https://astral.sh/uv/install.sh | sh     # installs uv to ~/.local/bin
source $HOME/.local/bin/env
cd ~ && git clone https://github.com/sastenm/lsev.git && cd lsev/web
 
# Create the venv with the system Python 3.12 (the one ROS uses), then install from the lockfile
uv venv --python /usr/bin/python3.12 --system-site-packages
uv sync --locked
cp .env.example .env            # then set LSEV_OPERATOR_TOKEN in .env
 
uv run pytest
uv run --env-file .env uvicorn backend.main:app --port 8000 --workers 1
```
 
Adding or changing a dependency: `uv add <package>==<version>` (or `uv add --dev ...` for test-only tools). This updates `pyproject.toml` and `uv.lock`
 
## Running on the Jetson
 
```bash
curl -LsSf https://astral.sh/uv/install.sh | sh 
source $HOME/.local/bin/env
git pull 
cd web
uv venv --python /usr/bin/python3.12 --system-site-packages   # if .venv doesn't exist yet
uv sync --locked
cp .env.example .env            # then set LSEV_OPERATOR_TOKEN in .env
```
 
Check ROS Jazzy is installed and visible from venv
```bash
source /opt/ros/jazzy/setup.bash && uv run python -c "import rclpy; print('rclpy ok')"
```
 
Run it and test on the Jetson itself
```bash
uv run --env-file .env uvicorn backend.main:app --host 0.0.0.0 --port 8000 --workers 1
curl http://localhost:8000/
```
 
Turn on the hotspot and connect
```bash
nmcli device | grep wifi                # confirm the name; likely wlP1p1s0
sudo nmcli device wifi hotspot ifname wlP1p1s0 ssid lsev-jetson password "enter-hotspot-password-here"
ip addr show wlP1p1s0                   # note the inet address, usually 10.42.0.1
```
 
On your laptop:
- Join lsev-jetson and open http://10.42.0.1:8000
## Environment variables
 
Read once at startup (`backend/config.py`). For local runs, put them in `web/.env` (copy
`.env.example`) and start with `uv run --env-file .env ...`. 
 
| Variable | Required | Default | Description |
|---|---|---|---|
| `LSEV_OPERATOR_TOKEN` | yes | none: the backend refuses to start | Shared operator token. Write endpoints need `Authorization: Bearer` followed by this token, otherwise 401. The `.env.example` placeholder is refused too |
| `LSEV_DB_PATH` | no | `web/lsev.db` | SQLite file for saved routes and the command log |
| `LSEV_MAP_TILES_DIR` | no | `web/tiles` | Offline map tiles (`{z}/{x}/{y}.png`) |
 
Relative paths, including the defaults, are resolved against `web/`, not the directory uvicorn starts
in. Absolute paths are used as given.
 
Safety timeouts (service call, staleness, heartbeat) are constants in code, not settings.

The database has no schema version. When the schema changes, stop the server and delete `lsev.db`,
`lsev.db-wal` and `lsev.db-shm` (saved routes and the command log are lost).
 
## Security
 
- **The backend is not the e-stop.** If it is down or misconfigured, pause and cancel from the browser
  don't work either: use the hardware e-stop.
- The operator token is a shared password: anyone who has it can upload, load and start
  routes. Never commit it. 
  The backend refuses to start without a token, or with the `.env.example` placeholder.
- Check order on write endpoints: a body over 64 KB gets 413 and malformed JSON gets 422 before
  the token is checked. A well-formed body with invalid fields gets 401. The endpoint never runs
  without the token.
- Plain HTTP over the Jetson hotspot is an accepted risk for now: the token is protected only
  by Wi-Fi encryption. Mitigations: a strong hotspot password, a token different from the hotspot password, physical supervision, and the hardware e-stop. 
- Future improvements: expand to use true OAuth2 with Password (and hashing), Bearer and JWT tokens to allow different users to login with different permissions. Use TLS to upgrade to HTTPS for encrypted communication (hide password and token in request).

## Tests
 
```bash
uv run pytest
```
 