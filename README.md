# ig-scheduler

Pubblica in automatico su Instagram (account Creator) le foto di `photos/`, secondo il calendario di `posts.json`.
Gira gratis su GitHub Actions. Nessun server, nessun servizio a pagamento.

## Come funziona

- `posts.json`: elenco dei post. Ogni post ha `id`, `when` (ora italiana, es. `2026-12-21T18:30`), `images` (1 foto = post singolo, 2-10 = carosello), `caption`, `status`.
- `scripts/publish.py`: pubblica il prossimo post in scadenza tramite l'API ufficiale di Instagram.
- `.github/workflows/pubblica.yml`: lo lancia ogni 20 minuti dalle 15 alle 22 circa (ora italiana). Dopo la pubblicazione aggiorna `status` a `published` e salva il link del post.

Stati: `pending` (da pubblicare), `published`, `missed` (saltato perche' in ritardo di oltre 12 ore), `error` (3 tentativi falliti).

## Aggiungere nuovi post

1. Metti le foto in `photos/` (JPEG, rapporto 4:5, es. 1440x1800, senza geolocalizzazione).
2. Aggiungi un blocco in `posts.json` con `"status": "pending"`.
3. Carica le modifiche su GitHub.

## Segreti da impostare (Settings -> Secrets and variables -> Actions)

- `IG_ACCESS_TOKEN`: token di accesso Instagram
- `IG_USER_ID`: id dell'account Instagram

Il token dura circa 60 giorni e va rinnovato prima della scadenza.

## Prova senza pubblicare

Actions -> "Pubblica su Instagram" -> Run workflow (lascia "dry_run" attivo). Mostra caption e immagini del primo post e controlla che gli URL delle foto siano raggiungibili.
