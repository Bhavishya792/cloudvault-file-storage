# CloudVault

A Flask web app for storing files on AWS S3 with automatic version tracking and temporary presigned share links.

Built by Bhavishya Garg under the **CodeC Technologies** traineeship program.

Live Demo: https://cloudvault-9e2x.onrender.com/

## Stack

- Python / Flask / Flask-Login / Flask-SQLAlchemy
- AWS S3 (`boto3`)
- SQLite (local) or PostgreSQL via `DATABASE_URL`

## Setup

1. Clone the repo and create a virtual environment:

   ```bash
   python -m venv env
   # Windows:
   env\Scripts\activate
   # macOS/Linux:
   source env/bin/activate
   ```

2. Install dependencies:

   ```bash
   pip install -r requirements.txt
   ```

3. Copy `.env.example` to `.env` and add your AWS bucket and credentials:

   ```bash
   cp .env.example .env
   ```

4. Run locally:

   ```bash
   python app.py
   ```

   Then open `http://localhost:5000`.

## Tests

```bash
pytest
```
