# GlitchGetaway

[![CI](https://github.com/jan-code26/glitchgetaway/actions/workflows/ci.yml/badge.svg)](https://github.com/jan-code26/glitchgetaway/actions/workflows/ci.yml)
[![Live Demo](https://img.shields.io/badge/demo-live-brightgreen?style=for-the-badge&logo=github)](https://glitchgetaway.tech/play/)
[![GitHub Pages](https://img.shields.io/badge/GitHub-Pages-blue?style=for-the-badge&logo=github)](https://jan-code26.github.io/glitchgetaway/portfolio/demo.html)
[![Python](https://img.shields.io/badge/python-3.10+-blue?style=for-the-badge&logo=python)](https://www.python.org)
[![Django](https://img.shields.io/badge/django-5.2-green?style=for-the-badge&logo=django)](https://www.djangoproject.com)

An educational puzzle escape room where users solve coding and logic puzzles to move from one glitched room to another. Learn coding while playing.

![Playing the first room: a wrong answer, then the right one, which opens room 2](portfolio/demo.gif)

## Try the Interactive Demo

**[Play the full game](https://glitchgetaway.tech/play/)** or **[try a sample puzzle](https://jan-code26.github.io/glitchgetaway/portfolio/demo.html)**. No installation required.

**[Read the guide](https://glitchgetaway.tech/guide/)** to see how to play, how the project was built step by step, and what's planned next.

The full game can take a moment to load if nobody has played recently.

## Repository Layout

```
glitchgetaway/          ← Django project package (settings, urls, wsgi)
escape/                 ← Django app (models, views, templates, tests)
escape/fixtures/        ← Sample fixture data for seeding the database
docs/images/            ← Screenshots used in this README
manage.py               ← Django management entry point
docker-compose.yml      ← Redis for local development
Dockerfile              ← Production image (Gunicorn)
k8s/                    ← Kubernetes manifests
requirements.txt        ← Python dependencies
portfolio/              ← GitHub Pages demo & portfolio site (not part of the Django app)
.github/workflows/      ← CI (ci.yml) and GitHub Pages deploy (pages.yml)
```

## Features

- **Multiple Programming Languages**: Learn HTML, CSS, JavaScript, Python, and more
- **Interactive Puzzles**: Solve real coding challenges in a fun, engaging format
- **AI-Powered Puzzle Generation**: Auto-generate puzzles using Anthropic Claude, OpenAI GPT, or Google Gemini
- **User Accounts**: Register and login to track your scores persistently
- **Live Game Timer**: Elapsed time counter ticks in real time during gameplay
- **Competitive Leaderboard**: Top-10 completions ranked by speed and accuracy, cached in Redis
- **GraphQL API**: Read rooms, the leaderboard and your own progress at `/graphql/`
- **Dark/Light Themes**: Comfortable coding experience with theme switching
- **Mobile Friendly**: Play anywhere, on any device
- **Terminal-Style Interface**: Authentic developer experience with command history
- **Admin Panel**: Add, edit, and manage puzzle rooms

## Quick Start

### Play the Full Game Locally

1. **Clone the repository**
   ```bash
   git clone https://github.com/jan-code26/glitchgetaway.git
   cd glitchgetaway
   ```

2. **Create and activate a virtual environment**
   ```bash
   python -m venv .venv
   source .venv/bin/activate   # Windows: .venv\Scripts\activate
   ```

3. **Install dependencies**
   ```bash
   pip install -r requirements.txt
   ```

4. **Run migrations**
   ```bash
   python manage.py migrate
   ```

5. **Create a superuser (admin)**
   ```bash
   python manage.py createsuperuser
   ```
   You'll be prompted to enter a username, email, and password. This account provides access to the Django admin panel at `/admin/`.

6. **Load sample rooms**
   ```bash
   python manage.py loaddata escape_rooms.json
   ```

7. **Start the server**
   ```bash
   python manage.py runserver
   ```

8. **Open your browser**
   Navigate to `http://localhost:8000` and start playing
   - Play the game: `http://localhost:8000/play/`
   - Admin panel: `http://localhost:8000/admin/` (use superuser credentials)

### Environment Variables

| Variable | Default | Description |
|---|---|---|
| `SECRET_KEY` | insecure dev key | Django secret key — **always set in production** |
| `DEBUG` | `True` | Set to `False` in production |
| `ALLOWED_HOSTS` | `*` | Comma-separated list of allowed hostnames |
| `ADMIN_PASSWORD` | — | Game admin terminal password. Admin login is off until you set it. Use lowercase letters and numbers only, because the game lowercases what you type |
| `DATABASE_PATH` | `db.sqlite3` in the project folder | Where to keep the SQLite database |
| `REDIS_URL` | — | Redis server for the leaderboard cache, such as `redis://localhost:6379/0`. Without it, each server process caches in its own memory |
| `AI_PROVIDER` | auto-detect | AI provider for puzzle generation: `anthropic`, `openai`, or `gemini` |
| `ANTHROPIC_API_KEY` | — | API key for Anthropic Claude (optional, for AI puzzle generation) |
| `OPENAI_API_KEY` | — | API key for OpenAI GPT (optional, for AI puzzle generation) |
| `GOOGLE_API_KEY` | — | API key for Google Gemini (optional, for AI puzzle generation) |

Example `.env` (not committed; load with your preferred tool or export manually):
```
SECRET_KEY=your-production-secret-key
DEBUG=False
ALLOWED_HOSTS=yourdomain.com,www.yourdomain.com
ADMIN_PASSWORD=your-secure-admin-password
ANTHROPIC_API_KEY=your-anthropic-key
```

### Production (Gunicorn + WhiteNoise)

```bash
python manage.py collectstatic --noinput
gunicorn glitchgetaway.wsgi
```

With `DEBUG=False`, cookies are only sent over HTTPS and static files are compressed and cached. Run `collectstatic` again after changing any of them.

### Docker and Kubernetes

The `Dockerfile` builds a production image that runs Gunicorn as a non-root user. The manifests in `k8s/` run it on Kubernetes together with Redis. To try it on your own computer, install [Docker](https://docs.docker.com/get-docker/), [kind](https://kind.sigs.k8s.io/) and kubectl, then:

```bash
# Build the image and load it into a local cluster
docker build -t glitchgetaway:local .
kind create cluster
kind load docker-image glitchgetaway:local

# Create the secrets, then deploy everything
kubectl apply -f k8s/namespace.yaml
kubectl -n glitchgetaway create secret generic glitchgetaway-secrets \
  --from-literal=SECRET_KEY="$(openssl rand -hex 32)" \
  --from-literal=ADMIN_PASSWORD=yourpassword
kubectl apply -k k8s
kubectl -n glitchgetaway rollout status deployment/glitchgetaway

# Play at http://localhost:8080/play/
kubectl -n glitchgetaway port-forward service/glitchgetaway 8080:80
```

![Terminal output: the glitchgetaway and redis pods are running, with their services and a bound 1 GiB volume](docs/images/kubernetes-pods.png)

| Resource | What it does |
|---|---|
| Deployments | Run the web app and Redis, with health probes, memory limits and read-only file systems |
| Init container | Runs database migrations before the web app starts |
| Services | Give the web app and Redis fixed names inside the cluster |
| ConfigMap and Secret | Keep settings and passwords out of the image. The Secret is created with `kubectl`, so it's never committed |
| PersistentVolumeClaim | Keeps the SQLite database when a pod is replaced |

**Limit:** the web app runs as a single pod, because SQLite is one file on one volume. An update therefore means a few seconds of downtime. Running more pods needs a database server such as PostgreSQL first.

CI deploys the manifests to a kind cluster on every pull request, then checks that the site responds and that the leaderboard is cached in Redis.

## How to Play

1. (Optional) **Register** at `/play/register/` or **Login** at `/play/login/` to save your score
2. Read the puzzle question carefully
3. Type your answer in the terminal input
4. Press Enter to submit
5. Use special commands:
   - `hint` - Get a hint after 3 attempts
   - `help` - Show available commands
   - `clear` - Clear the terminal screen
   - `leaderboard` - Jump to the leaderboard
6. Solve all rooms to escape the glitch
7. View your time, attempts, and rank on the **Success** screen
8. Challenge others by checking `/play/leaderboard/`

## Admin Features

Set `ADMIN_PASSWORD`, then access the admin terminal with:
```
sudo login <ADMIN_PASSWORD>
```

Available admin commands:
- `list_rooms` - View all puzzle rooms
- `add_room` - Add a new puzzle room
- `delete_room <id>` - Remove a room
- `upload_rooms` - Bulk upload rooms via JSON
- `generate_puzzles` - Open the AI generation UI
- `logout` - Exit admin mode

Admin UI routes:
- Admin terminal: `http://localhost:8000/play/admin-terminal/`
- AI generation UI: `http://localhost:8000/play/admin-generate-puzzles/`

## AI-Powered Puzzle Generation

GlitchGetaway can automatically generate new puzzles using AI. Supports **Anthropic Claude**, **OpenAI GPT**, and **Google Gemini**.

### Setup

1. Install AI dependencies (already in requirements.txt):
   ```bash
   pip install anthropic openai google-generativeai python-dotenv
   ```

2. Set your API key as an environment variable:
   ```bash
   export ANTHROPIC_API_KEY="your-api-key"
   # OR
   export OPENAI_API_KEY="your-api-key"
   # OR
   export GOOGLE_API_KEY="your-api-key"
   ```

3. (Optional) Specify which provider to use:
   ```bash
   export AI_PROVIDER="anthropic"  # or "openai" or "gemini"
   ```

### Generate Puzzles

#### Option A: Terminal command

Generate puzzles by topic:
```bash
python manage.py generate_puzzles --topic "CSS" --count 5
```

Generate with custom prompt:
```bash
python manage.py generate_puzzles --prompt "Create puzzles about Python list comprehensions"
```

Specify a provider:
```bash
python manage.py generate_puzzles --topic "JavaScript" --count 3 --provider anthropic
```

This command stores generated entries as `GeneratedPuzzle` objects with `Pending Review` status for approval in `/admin/escape/generatedpuzzle/`.

#### Option B: Admin UI (auto-publish flow)

1. Enter admin mode in the game terminal: `sudo login <ADMIN_PASSWORD>`
2. Open AI generation UI with `generate_puzzles` command (or visit `/play/admin-generate-puzzles/`)
3. Fill in topic/count/provider/prompt
4. Check the required confirmation checkbox for live publishing
5. Submit `Generate + Auto-Approve`

The UI auto-approves successful generated puzzles directly into live `Room` entries.

#### UI Safety and Visibility

- Required explicit publish confirmation checkbox before submission
- Duplicate-room prevention in auto-approve flow (same title + question is blocked)
- Duplicate prevention banner when duplicates are skipped
- Generation summary card with counts:
  - Generated
  - Published
  - Duplicates Prevented
  - Skipped
- Expandable details panel for skipped/error reasons

### Error Handling & Troubleshooting

**Enhanced JSON Parsing** (March 2026)

The AI puzzle generation now includes robust error handling for response parsing:

- **Markdown Code Block Support**: Automatically extracts JSON from responses wrapped in ````json` code blocks
- **Flexible Format Detection**: Handles AI responses that include explanatory text before/after the JSON
- **Custom Prompt Protection**: Automatically appends JSON format instructions to custom prompts if not already present
- **Detailed Error Messages**: Shows a preview of the actual AI response when parsing fails, making debugging easier

**Common Issues:**

- **"No JSON array found"**: Previous versions couldn't handle markdown-wrapped responses. Now automatically extracts JSON from code blocks.
- **Custom prompts failing**: Custom prompts now automatically get JSON format requirements added unless they already mention "json".
- **AI adding explanations**: The parser now strips explanatory text and finds the JSON array anywhere in the response.

If generation still fails, check the error message preview to see exactly what the AI returned.

## GraphQL API

`/graphql/` is a read-only GraphQL API, built with Strawberry. Open it in a browser to write queries in GraphiQL, or send a POST request:

```bash
curl http://localhost:8000/graphql/ \
  -H 'Content-Type: application/json' \
  -d '{"query": "{ leaderboard(limit: 3) { rank displayName elapsedDisplay } }"}'
```

| Query | Returns |
|---|---|
| `rooms` | Every room's title and description, in playing order |
| `leaderboard(limit)` | The fastest games, up to 10 |
| `progress` | Rooms solved and the current puzzle, for the player behind the session cookie |

![GraphiQL showing a query for the player's progress and the top three games, next to its JSON result](docs/images/graphiql.png)

**Design:**

- **One request per screen:** a client can ask for progress and the leaderboard together, and gets only the fields it names.
- **No spoilers:** answers and hints aren't in the schema, and only the current room's question is returned.
- **Shared cache:** `leaderboard` uses the same cached results as the leaderboard page.
- **Query limits:** a request can have at most 10 aliases and 1,000 tokens, so one request can't ask for the same data thousands of times.

The schema is in `escape/schema.py`, and the tests are `GraphQLTests` in `escape/tests.py`.

## Redis Caching

**Problem:** every visit to the leaderboard sorted all finished games in the database, even when nothing had changed.

**Design:**

- **Cache-aside:** the page looks for `leaderboard:top10` in Redis first. If it isn't there, the page reads the top 10 from the database and caches them for 30 seconds.
- **Cache invalidation:** finishing a game deletes the key, so a new score shows up on the next visit. Other changes, such as edits in the Django admin, show up within 30 seconds.
- **Works without Redis:** if `REDIS_URL` isn't set, Django's in-memory cache is used. Each server process then has its own copy, so a new score can take up to 30 seconds to show everywhere.
- **Survives a Redis outage:** if Redis stops responding, the error is logged and the page reads from the database.

**Run it with Docker Compose:**

```bash
docker compose up -d redis
export REDIS_URL=redis://localhost:6379/0   # or set it in .env
python manage.py runserver
```

Open `http://localhost:8000/play/leaderboard/`, then look for the key:

```bash
docker compose exec redis redis-cli KEYS '*'
```

![Terminal output: the Redis container is healthy and holds the key glitchgetaway:1:leaderboard:top10, which expires in 12 seconds](docs/images/redis-leaderboard-key.png)

The code is in `_top_runs()` in `escape/views.py`, and the tests are `LeaderboardCacheTests` and `CacheSettingsTests` in `escape/tests.py`.

## Running Tests

```bash
python manage.py test escape
```

The tests don't need Redis.

## Technologies Used

- **Backend**: Django 5.2, Python 3.10+
- **API**: GraphQL (Strawberry)
- **Caching**: Redis (django-redis), Docker Compose for local development
- **Frontend**: HTML5, CSS3, JavaScript
- **AI Integration**: Anthropic Claude, OpenAI GPT, Google Gemini (for puzzle generation)
- **Styling**: Custom terminal-themed CSS with animations
- **Deployment**: GitHub Pages (demo), Gunicorn + WhiteNoise (full app), Docker and Kubernetes manifests

## Contributing

Contributions are welcome. Feel free to:
- Add new puzzle rooms
- Improve the UI/UX
- Add new features
- Fix bugs
- Improve documentation

## License

This project is open source and available under the [MIT License](LICENSE).

## Author

Created by [jan-code26](https://github.com/jan-code26)

---

**[Star this repo](https://github.com/jan-code26/glitchgetaway)** if you find it useful.
