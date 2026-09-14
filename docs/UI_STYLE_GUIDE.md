# Momentum UI style guide

This is the agreed first-pass visual language for Momentum. Apply it to every
feature unless the team agrees a documented change.

## Design direction

Use a clean, accessible academic dashboard style: calm navy navigation, blue
primary actions, generous whitespace, and plain language. The application is a
time tracker, so information clarity is more important than decorative effects.

Bootstrap 5 is the shared component baseline. Use Bootstrap components first,
then use `momentum/static/css/app.css` for the Momentum tokens and small
overrides. Do not add another CSS framework.

## Colour tokens

| Use | Token | Value |
| --- | --- | --- |
| Header / high-emphasis navigation | `--momentum-navy` | `#12355b` |
| Primary actions and links | `--momentum-blue` | `#1769aa` |
| Primary hover | `--momentum-blue-dark` | `#0f4d80` |
| Positive / ownership accent | `--momentum-teal` | `#167d7f` |
| Warning / attention accent | `--momentum-orange` | `#c56a18` |
| Main text | `--momentum-ink` | `#172033` |
| Muted text | `--momentum-muted` | `#5f6b7a` |
| Page background | `--momentum-background` | `#f5f7fb` |

Use red only for destructive actions or validation errors. Do not introduce
unrelated accent colours for individual pages.

## Layout and components

- Use the shared `.site-header` and `.brand` from `base.html`.
- Keep page content in Bootstrap `.container` and place dense forms/tables in
  an `.app-panel` or Bootstrap card.
- Use Bootstrap `btn btn-primary` for the main action. Reserve outline-danger
  styling for destructive actions.
- Use sentence case for headings and buttons: `Create project`, not
  `CREATE PROJECT`.
- Forms must have visible labels, concise help text, and errors placed close to
  the relevant input.
- Format dates/times consistently after the team agrees the display format;
  store timestamps in PostgreSQL with timezone.

## Responsive and accessibility rules

- Build mobile-first. At narrow widths, actions become full width and tables
  must scroll horizontally rather than break the layout.
- Do not use colour as the only way to express state; add text or an icon with
  accessible text.
- Every input needs a programmatic label. Every image needs meaningful `alt`
  text, or an empty alt attribute if purely decorative.
- Preserve keyboard focus and use native buttons/links for actions.
- Maintain readable contrast; do not place muted text on coloured backgrounds.

## Shared-file ownership

Coordinate in the team chat before changing `base.html`, `app.css`, or this
guide. Feature owners may add feature-local CSS only when the existing shared
tokens/components cannot express the requirement.
