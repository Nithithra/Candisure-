# Candisure (prototype)

Needs Python 3.10+, Chrome or Edge, a webcam and an internet connection (vision models load from jsDelivr and Google; the Whisper speech model downloads from Hugging Face on first start).

## Run on Windows (in the project folder)
    python -m venv venv
    venv\Scripts\python -m pip install -r requirements.txt
    venv\Scripts\python app.py
## Run on macOS or Linux
    python3 -m venv venv
    venv/bin/python -m pip install -r requirements.txt
    venv/bin/python app.py

Open http://localhost:5000 . Each recruiter signs up and sees only their own sessions.
Create a session, open the candidate link in a separate window (side by side), tick consent and start.

Tests: `venv\Scripts\python test_app.py` (Windows) or `venv/bin/python test_app.py`.

## Limits
- Localhost works on one computer only. Other devices need HTTPS hosting.
- Not for real candidates: no rate limiting, no automatic data deletion, development server.
- Candidate-side detection can be tampered with. Alerts are not proof of misconduct.
- To reset everything, stop the app and delete candisure.db and candisure.db.key.

## Problems
- "python" not found: install Python and tick "Add to PATH" (or use `py`).
- Port 5000 busy (macOS AirPlay uses it): change `port=5000` in app.py and use that port.
