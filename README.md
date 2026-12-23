err-backend-gitter
==================

*This is a backend plugin for [Errbot](https://errbot.io/) to connect to [Gitter](https://gitter.im/).*

[![Screenshot](https://raw.githubusercontent.com/errbotio/err-backend-gitter/master/screenshot.png)](#screenshot)


Installation
------------

### Using `pip` (entry point package)

```bash
pip install git+https://github.com/errbotio/err-backend-gitter.git
```

Errbot will automatically discover the backend via the `errbot.backend_plugins` entry point.
Set the backend in your `config.py`:

```python
BACKEND = "Gitter"
```

### From a local git checkout (`BOT_EXTRA_BACKEND_DIR`)

```bash
git clone https://github.com/errbotio/err-backend-gitter.git
pip install -r err-backend-gitter/requirements.txt
```

Then configure your `config.py`:

```python
BACKEND = "Gitter"
BOT_EXTRA_BACKEND_DIR = "/path/to/err-backend-gitter/src/err_backend_gitter"
```


Configuration & Authentication
------------------------------

You can either register an OAuth application or use a personal access token for a dedicated bot user.

### Personal access token (dedicated bot user)

1. Authenticate as the bot user (a private/incognito browser window helps).
2. Visit `https://developer.gitter.im/apps` to retrieve your personal access token.
3. Add the token to your `config.py`:

```python
BACKEND = "Gitter"

BOT_IDENTITY = {
    "token": "your-gitter-access-token",
}

BOT_ADMINS = ("@your-username",)
CHATROOM_PRESENCE = ("org/room",)
```

### OAuth application helper

1. Install the optional OAuth helper dependency:

   ```bash
   pip install "errbot-backend-gitter[oauth]"
   ```

2. Run the interactive OAuth helper script:

   ```bash
   python -m err_backend_gitter.oauth
   ```


Usage
-----

Start Errbot with your configured `config.py`:

```bash
errbot -c /path/to/config.py
```

The bot will join the rooms listed in `CHATROOM_PRESENCE` and listen to direct (one-to-one) contacts.


Testing & Development
---------------------

Requires Python 3.12 or newer.

1. Create a virtual environment and install the backend with development dependencies:

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install ".[dev]"
   ```

2. Run the test suite:

   ```bash
   pytest -v
   ```

3. Run linting, import sorting, and formatting checks (or install the git pre-commit hook):

   ```bash
   ruff check .
   ruff format --check .
   ```

   To run checks automatically before every commit:

   ```bash
   pre-commit install
   pre-commit run --all-files
   ```
