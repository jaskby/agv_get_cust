# Task 9 recovery workflow QA

Date: 2026-08-21

Automated evidence: `tests/test_recovery_workflow.py`

The test exercises the complete recovery boundary with temporary files and runtime-generated credentials:

1. Start the real FastAPI app to initialize a SQLite database and bootstrap an administrator.
2. Change the administrator password, create a sales account, and save a known customer.
3. Create a consistent backup with SQLite's online backup API.
4. Restore that backup into a new SQLite database file.
5. Start a second FastAPI app configured to use the restored file.
6. Log in through the HTTP form as both administrator and sales, including real CSRF handling.
7. Query the known customer and open its restored detail page.
8. Assert that runtime-generated session and password values do not appear in captured output or logs.

Run the focused evidence with:

```bash
pytest -q tests/test_recovery_workflow.py
```

No fixed password or session secret is stored in the test or this document. The temporary databases, backup, and generated credentials are discarded when the test finishes.
