"""One-command start:  python -m backend   → API on http://localhost:8000 (docs at /docs)."""

import uvicorn


def main() -> None:
    uvicorn.run("backend.api.app:create_app", factory=True, host="127.0.0.1", port=8000)


if __name__ == "__main__":
    main()
