# Team workflow

Read [UI_STYLE_GUIDE.md](UI_STYLE_GUIDE.md) and
[NAMING_CONVENTIONS.md](NAMING_CONVENTIONS.md) before creating a feature branch.

## Before feature development

1. Agree the first sprint scope with the Product Owner.
2. Assign a primary owner and reviewer for each selected Jira story.
3. Agree database and route interfaces before two people edit the same area.
4. Keep user credentials, database credentials, and API tokens in local
   `.env` files only.

## Git workflow

```powershell
git switch main
git pull origin main
git switch -c feature/scrum-xx-short-description
```

Make one focused change, run the tests, then open a pull request for teammate
review. Merge into `main` only after review.

## Shared areas

- `momentum/__init__.py`: application configuration and blueprint registration.
- `momentum/templates/base.html`: shared layout.
- `momentum/static/`: shared presentation assets.

Coordinate changes to shared areas in the team chat first. New feature routes,
templates, database scripts, and tests should be added only when their Jira
story enters a sprint.
