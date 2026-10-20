# Momentum naming conventions

Apply these conventions consistently so feature branches merge cleanly.

| Area | Convention | Example |
| --- | --- | --- |
| Python files, functions, variables | `snake_case` | `create_project`, `project_id` |
| Python classes | `PascalCase` | `RegistrationTests` |
| Flask blueprints | short feature noun | `auth`, `projects`, `timeline` |
| Route URLs | lower-case, hyphen-separated where needed | `/projects/new`, `/time-entries/new` |
| Template folders/files | feature folder and `snake_case` filename | `templates/auth/register.html` |
| Static assets | lower-case hyphenated filenames | `project-card.css` |
| PostgreSQL tables/columns | lower-case `snake_case`; plural tables | `project_members`, `created_at` |
| Primary/foreign keys | `<entity>_id` | `user_id`, `project_id` |
| Database constraints/indexes | `<table>_<purpose>` | `users_email_ci_unique` |
| Git feature branches | `feature/scrum-<number>-short-description` | `feature/scrum-36-registration` |
| Chore/documentation branches | `chore/short-description` | `chore/shared-conventions` |
| Commit messages | Jira key plus imperative summary | `SCRUM-36 implement user registration` |

## Folder ownership

- `momentum/routes/`: feature-specific HTTP handlers and blueprint registration.
- `momentum/services/`: shared validation, calculations, and feature rules.
- `momentum/repositories/`: reusable parameterised queries using caller-owned transactions.
- `momentum/auth.py`, `project_access.py`, and `timezones.py`: shared cross-feature policies.
- `momentum/templates/<feature>/`: templates for that feature.
- `tests/test_<feature>.py`: focused automated tests.
- `sql/`: ordered, repeatable PostgreSQL scripts. Coordinate schema changes with
  the database owner before merging.
- `momentum/templates/base.html`, `momentum/static/css/app.css`, and
  `momentum/__init__.py`: shared integration files; announce intended changes
  before editing.

Do not use abbreviations that only one team member understands, nor mix casing
styles for the same concept (for example, do not alternate between `timeEntry`,
`time_entry`, and `time-entry` in the same layer).

Use the Ruff settings in `pyproject.toml` for consistent Python imports and formatting.
See [the architecture guide](ARCHITECTURE.md) for feature ownership and verification commands.
