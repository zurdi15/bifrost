# Message guidelines

A notification is read on a phone, often without the terminal at hand. One notification = one
task finished (or blocked). No progress pings unless the user asks for them.

## Shape

The Bifrost app shows the status (its icon and colour), the title, `project · host`, and the body:

```
turtletrips 1.7.0 desplegado                         status ok
turtletrips · ginnugagap

Imagen ghcr.io/zurdi15/turtletrips:1.7.0 desplegada en el clúster.
Argo: turtletrips Synced/Healthy. Health: HTTP 200.

Novedades 1.7.0:
- Moneda secundaria por viaje (p. ej. VND), elegible junto a la base en el formulario del viaje.
- En el gasto, la moneda se elige con principal · secundaria · otra.
```

1. **Status** (`-s`): `ok` done · `fail` it broke · `warn` done with a caveat · `info` for the
   record · `ask` you need an answer. `fail`, `warn` and `ask` are alerts: they are the ones the
   hub's rules usually push to the phone at once.
2. **Title** (`-t`): `project version verb`. Short, one line, past tense, no full stop:
   `turtletrips 1.7.0 desplegado`, `Tests rotos en bifrost`, `Migración de immich terminada`.
   No icon: the status draws it.
3. **Context** (automatic): the project comes from the git repo, the host is this machine. When
   what matters is the target (a deploy), pass it with `-H`.
4. **Body**, in this order:
   - **What was done**, in a sentence or two, with the identifiers to check it (image, tag,
     commit, path).
   - **How it was verified**: Argo state, HTTP code, tests green… If something could not be
     verified, say so.
   - **What is new** (releases only): `Novedades X.Y.Z:` and one `- ` line per change, told for
     the app's user, not for whoever reads the code.
   - **Next step** if there is one, or the exact question when the status is `ask`.
5. **Link** (`-u`, optional): the release, PR or run the notification is about.
6. **Tag** (`--tag`, optional): threads notifications about the same thing
   (`deploy:turtletrips:1.7.0`).

## Rules

- In the user's language.
- Plain text: no Markdown, no HTML, no code blocks.
- Self-contained: whoever reads it does not see the terminal. No "see above".
- Short: it fits a phone screen. The hub takes 200 characters of title and 4000 of body.
- No secrets: no tokens, keys or whole files.
- `fail` carries the exact error (one line) and where: `npm run build: TS2345 en
  src/api/client.ts:88`.
- Exit `0` = delivered to the hub. Otherwise the reason goes to stderr: tell the user in the
  terminal, do not retry in a loop.
