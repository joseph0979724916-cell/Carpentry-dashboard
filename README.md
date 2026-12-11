# Carpentry Dashboard (Python / Flask)

A small Flask app for tracking woodworking jobs, client payments, revenue
growth and marketing ideas — with a password-protected cover page and
optional AI-assisted materials suggestions from a job photo.

## Setup

```bash
cd carpentry-dashboard
python3 -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

Then open **http://127.0.0.1:5000** in your browser.

The first run creates `dashboard.db` (SQLite) next to `app.py`, seeded with
a few sample jobs, payments and ideas so you can see how it looks.

## Setting a password

Open the cover page → "Edit cover page" → set a password. It's stored as a
salted hash (not plain text) and checked server-side — stronger than the
JavaScript-only lock from the web version.

## Enabling photo-based material suggestions

This feature calls the Anthropic API directly, so it needs your own API key:

```bash
export ANTHROPIC_API_KEY="your-key-here"   # Windows: set ANTHROPIC_API_KEY=...
```

Without a key, the "Suggest materials from photo" button on a job still
appears once a photo is attached, but it will show a message asking you to
set the key instead of a suggestion.

## Currency

Amounts are shown in **kwacha (K)**. Change the `CURRENCY` constant near the
top of `app.py` if you need a different symbol.

## Deploying it somewhere public

Running `python app.py` only serves your own computer. To get a real web
address, deploy it to a host that runs Python (e.g. Render, Railway, a VPS,
PythonAnywhere) and run it with a production server such as gunicorn:

```bash
pip install gunicorn
gunicorn -w 2 -b 0.0.0.0:8000 app:app
```

Set `FLASK_SECRET_KEY` to a fixed random string in that environment so
login sessions survive restarts.
