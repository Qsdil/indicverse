# Jnana Graph

Jnana Graph checks quotes from the Indian scriptures against stored, reviewed editions.
All the services run on your computer. After the first start, the system works offline.

## What you need

- Docker with Compose.
- 6 GB of memory for Docker.
- 15 GB of free disk space. With the small Ollama image, you need 5 GB.
- `openssl` and `bash`.

Run all the commands from the directory of this file.

## First start

Do the steps in this sequence.

1. Make the settings file. Then write the two secrets into it.

   ```bash
   [ -f .env ] || cp .env.example .env
   chmod 600 .env
   sed -i "s/^POSTGRES_PASSWORD=$/POSTGRES_PASSWORD=$(openssl rand -hex 32)/" .env
   sed -i "s/^JG_SECRET_KEY=$/JG_SECRET_KEY=$(openssl rand -hex 32)/" .env
   ```

   Do not change `POSTGRES_PASSWORD` after the first start. The database keeps the first password.

2. Build the small Ollama image. It uses only the CPU, and it works only on amd64 (x86-64).
   On a different processor, for example arm64, skip this step.
   To use the official image, skip this step. Its download has a size of 3.5 GB.

   ```bash
   docker build -t jnana-ollama-cpu:0.40.24 - < docker/ollama-cpu.Dockerfile
   sed -i "s/^# JG_OLLAMA_IMAGE=/JG_OLLAMA_IMAGE=/" .env
   ```

3. Build the images of the application.

   ```bash
   docker compose build
   ```

4. Create the signing key. The api does not start without it.

   ```bash
   docker compose run --rm --no-deps api python -m app.cli gen-signing-key
   ```

5. Start the services. The api makes the database tables.

   ```bash
   docker compose up -d --wait
   curl -fsS http://localhost:8080/api/health
   ```

   The answer is `{"status":"ok","database":"ok"}`.

6. Load the embedding model. It has a size of 1.2 GB.

   ```bash
   scripts/load-models.sh
   ```

   Load the model before you release texts. See "Embedding jobs that failed".

7. Create the first SuperAdmin. The command asks for a password with 12 or more characters.

   ```bash
   docker compose exec api python -m app.cli create-superadmin --email admin@example.org --name "First Admin"
   ```

8. Open <http://localhost:8080/staff/login>. Log in, and set up your authenticator app.

The public page is <http://localhost:8080>. To use a different port, change `JG_HTTP_PORT` in `.env`.

### Load the model without internet

1. On a computer with internet, do the first start. Then write the model to a file.

   ```bash
   scripts/load-models.sh --export models.tar
   ```

2. Copy the file to the offline computer. Then read it.

   ```bash
   scripts/load-models.sh --from-file models.tar
   ```

The offline computer also needs the images. Use `docker save` and `docker load` to copy them.

## The import format

`import-texts` reads one JSON file. The file has these fields:

- `edition_code` and `area`: mandatory.
- `passages`: each one has `ref` and `padas`. `chapter` and `verse` are optional.
- `translations`: each one has `ref`, `language`, `translator`, and `text`.
- `commentaries`: each one has `ref`, `commentator`, `school`, `language`, and `text`.

All the fields of a translation and of a commentary are mandatory.
If you do not know the `school` of a commentary, write `Not stated`.
The file must have a minimum of one passage, translation, or commentary.
The fields `label`, `source_url`, `retrieved_at`, and `licence_note` are optional. They tell the
origin of the file, and the import does not store them.
Each other field stops the import. A field name that starts with `_` is a note.

## Import the sample

The sample has 92 verses of the Bhagavad Gita, with an English translation of each verse.
Three different persons must import, approve, and release a text.

1. On the Register page, add a source. Use the code `BG` and the area "Gita and Yoga".
2. Add an edition of this source. Use the code `BG-SAMPLE`.
3. Import the texts. Use the email of your SuperAdmin.

   ```bash
   docker compose exec api python -m app.cli import-texts seed/gita_sample.json --actor-email admin@example.org
   ```

4. On the Users page, add a reviewer for the area "Gita and Yoga". Add also a second SuperAdmin.
5. The reviewer approves the items on the Review page.
6. The second SuperAdmin releases the items on the Releases page.

The public page then finds the verses. The worker makes the embeddings after the release.

To use the full Gita, import `seed/gita_full.json` in place of the sample. It has 700 verses in
18 chapters, with the translation by Annie Besant (1922). Use the edition code `BG-BESANT-1922`
in step 2. Do not import the two files into one system, because each sample verse then shows two
times. The field `licence_note` in the file gives the sources and the licence. Make sure that the
licence is correct for your country before you publish the text.

To measure the quality of the Quote Checker, run the sample quote set:

```bash
docker compose exec api python -m app.cli run-quote-set seed/quote_set_sample.json
```

To select the limit of the meaning search (`quote.semantic_min`), measure the paraphrases and the
misattributed quotes:

```bash
docker compose exec api python -m app.cli measure-semantic seed/semantic_set_sample.json
```

The two commands need the embedding model. They stop with a message if it is not available.

## Load the sample rules and run the test sets

The sample has 8 rules for daily problems and 6 arithmetic rules. No expert examined them.
Before the public uses the application, an expert must replace or approve each rule.

1. Import and release the Gita sample. See "Import the sample".
2. On the Register page, add a source with the code `ARITHMETIC-SAMPLE` and the area "Mathematics".
   Use the title "Arithmetic sample (not a scripture)". Add an edition with the same code and title.
3. Import `seed/arithmetic_sample.json` with `import-texts`. A reviewer approves it, and a
   SuperAdmin releases it. The project wrote this text. It is not a scripture.
4. Load the rules. They are drafts.

   ```bash
   docker compose exec api python -m app.cli load-rules seed/sample_rules.json --actor-email admin@example.org
   ```

5. Two different persons approve each rule. One of them is an expert in the area of the rule.
   Then a SuperAdmin who is not the author releases the rules.
6. Optional: load two sample procedures. They need the arithmetic sample and the full Gita
   (`seed/gita_full.json`). No expert examined them. The procedure of the area "Ayurveda" has no
   Ayurveda source, so each of its lines has the label INFERENCE. Approve and release them as in
   step 5.

   ```bash
   docker compose exec api python -m app.cli load-rules seed/sample_procedures.json --actor-email admin@example.org
   ```

7. Load the test sets. A set is locked after the load. A changed file gives a new version.

   ```bash
   docker compose exec api python -m app.cli load-test-set seed/sample_engine_set.json --name engine_sample --kind engine --actor-email admin@example.org
   docker compose exec api python -m app.cli load-test-set seed/quote_set_sample.json --name quote_sample --kind quote --actor-email admin@example.org
   ```

8. Run a set.

   ```bash
   docker compose exec api python -m app.cli run-test-set engine_sample --path engine
   docker compose exec api python -m app.cli run-test-set quote_sample
   ```

The paths `llm_alone` and `rag` give a comparison. Their answers are only for the staff.
The option `--no-llm` runs the engine without the LLM. Do not compare this run with a run that had
an LLM. The report has the id of the run. The area "Mantra and Tantra" is closed. The other areas
are open for the public. To open a closed area, a SuperAdmin sends the id of a passed run to
`PUT /api/v1/areas/<area>`.

Write the commit of the code in `JG_GIT_VERSION` in the file `.env`. A test run keeps this value.

## Upload limits

- The maximum size of a file is 200 MB.
- An upload must have a `Content-Length` header. A chunked upload gets the status 411.
  Only a chunked upload of 8 KB or less can pass, because nginx finds its length first.

## Add the text of a file

The developer or a SuperAdmin does these steps.

1. On the Register page, add the edition. If the public can see the page images, select
   "Show the page images".
2. On the Register page, upload the file of the edition.
3. On the Intake page, select the edition. Wait until the status of the file is "Done".

For an e-text or a PDF with text, select "Show the verses". Select the verses and the area.
Then select "Send to review". In a text file, a mark such as `॥ 2.47 ॥` ends each verse.

A scan has no text. The worker reads each page with two OCR engines. Then do steps 1 to 4 for
each page, and steps 5 and 6 one time:

1. On the Intake page, select "Show the verses" for the file.
2. Write the page number. Then open the page text editor.
3. Compare the two OCR results with the image. Correct the text, and save it.
4. A reviewer approves the page text on the Review page.
5. On the Intake page, select the edition and "Show the verses" again. Write the first page and
   the last page. Then select "Read these pages".
6. Select the verses and the area. Then select "Send to review".

After this, a reviewer approves the verses and a SuperAdmin releases them.
The SuperAdmin must not be the author or an approver of a verse.

## HTTPS

1. Put `fullchain.pem` and `privkey.pem` in one directory outside this repository.
2. Make the file `docker-compose.override.yml`. Write the path of your directory in it.

   ```yaml
   services:
     web:
       ports:
         - "443:443"
       volumes:
         - /path/to/certs:/etc/nginx/certs:ro
   ```

3. Set `JG_COOKIE_SECURE=true` in `.env`. After this, the staff login works only with HTTPS.
4. Run `docker compose up -d --wait`.

After you replace the certificate, run `docker compose restart web`.

## Login limits

- After five wrong passwords or codes, the user must wait before the next try.
  The wait time starts at 30 seconds and grows to a maximum of 15 minutes.
- The api counts the wrong passwords for each email and address together.
  So a person at a different address cannot keep a user out. One IPv6 network (/64) is one address.
- If users share one address, one person can keep a different user out. The next section gives examples.
- The api counts the wrong codes for each user. Only a person with the correct password can send a code.
- A correct password or code, or 24 hours without a failure, sets the count to zero.
  The count of the wrong passwords also starts again each day at 00:00 UTC.
- Each code of an authenticator app works one time.
- A complete login closes the other sessions of the user.

## Rate limits and the address of a user

The api counts the requests of each address. It accepts an address only from the service `web`.
`JG_TRUSTED_PROXIES` sets the proxies that the api accepts. Its default value is `web`.
If you have an old `.env` with a network in this setting, delete that line.

In these two situations, all the users have the same address, so they share one limit:

- Docker Desktop, or a port forward, replaces the address of the user.
- A different proxy is in front of `web`. The service `web` then sees only that proxy.

## Change JG_SECRET_KEY

`JG_SECRET_KEY` encrypts the authenticator secrets of the users. The api derives a separate key for
each purpose from it. After a change of `JG_SECRET_KEY`, the api cannot read the old secrets.
The second step of the login then gives the error `totp_unreadable`.

Change the key only if a different person possibly knows it. Do these steps:

1. Make a backup. Keep a copy of the old `.env`.
2. Write the new key in `.env`. Then run `docker compose up -d --wait`.
3. Delete the old authenticator secrets and all the sessions.

   ```bash
   docker compose exec db psql -U jg -d jnana --single-transaction \
     -c "UPDATE users SET totp_enabled = false, totp_secret_enc = NULL" \
     -c "DELETE FROM sessions"
   ```

4. Tell each staff user to log in immediately and to set up the authenticator app again.
   Until then, the password alone is sufficient to set up a new app for that user.

This also applies when you go back to an older version of the application. The older version cannot
read the authenticator secrets that the newer version wrote. Do steps 3 and 4 after the return.

## Back up and restore

```bash
scripts/backup.sh
```

The script writes one file to the `backups` volume. It keeps the last 14 files.
The file has only the database. Keep these three items also in a safe location:

- The file `.env`. The authenticator codes of the users need its `JG_SECRET_KEY`.
- The `files` volume. It has the uploaded files and the signing key.
- A copy of the backup on a different computer.

To see the backups, and to copy one of them out of the volume:

```bash
docker compose exec db ls /backups
docker compose cp db:/backups/jnana-20261219-101500.dump .
```

To copy the `files` volume. This file has the private signing key, so keep it secret. Do not commit it:

```bash
install -m 600 /dev/null jnana-files.tar
docker compose exec -T api tar -cf - -C /data files keys > jnana-files.tar
```

To restore the database:

```bash
scripts/restore.sh jnana-20261219-101500.dump
```

The script asks for a confirmation. It stops the api and the worker during the restore.
If an error occurs before the end of the restore, the database keeps its old data.
If only the deletion of the old database `jnana_old` fails, the restore is complete, but the script
ends with an error. Delete the old database by hand:

```bash
docker compose exec db dropdb -U jg jnana_old
```

If you stop the script with Ctrl-C, the restore can continue in the `db` container.
Do not start the script again until the restore ends. This command shows the restore while it runs:

```bash
docker compose exec db psql -U jg -d postgres \
  -c "SELECT pid FROM pg_stat_activity WHERE datname = 'jnana_restore'"
```

If you use the optional Neo4j copy, fill it again after a restore. Until then, the copy can have items
that the restored database does not have:

```bash
docker compose exec api python -m app.cli rebuild-graph
```

Run this command also at each start of the copy after a time without it. Without the copy, the worker
deletes the waiting changes that are older than 7 days.

During the restore, the disk must have space for a second copy of the database.
You can restore a backup of an older version of the application. The api then updates the tables.
Do not restore a backup of a newer version of the application. The api cannot read its tables.

To restore on a new system:

1. Put the old `.env` in this directory. Do steps 2 and 3 of the first start.
2. Restore the `files` volume in place of step 4. Do not create a new signing key.

   ```bash
   docker compose run --rm --no-deps -T api tar -xf - -C /data < jnana-files.tar
   ```

3. Do steps 5 and 6 of the first start.
4. Copy the backup into the volume. Then restore it.

   ```bash
   docker compose cp jnana-20261219-101500.dump db:/backups/
   scripts/restore.sh jnana-20261219-101500.dump
   ```

## Embedding jobs that failed

The worker tries each job ten times in about three hours. Each wait is longer than the last one.
If the model is not there in this time, the job fails.
The Quote Checker then does not find a text by its meaning. To see the failed jobs:

```bash
docker compose exec db psql -U jg -d jnana -c "SELECT id, type, error FROM jobs WHERE status = 'failed'"
```

Load the model. Then start the failed jobs again:

```bash
docker compose exec db psql -U jg -d jnana -c "UPDATE jobs SET status = 'queued', attempts = 0, run_after = now() WHERE status = 'failed'"
```

## Run the tests

The backend tests need [uv](https://docs.astral.sh/uv/) and a test database on port 5433:

```bash
docker compose -f docker-compose.test.yml up -d --wait
scripts/test-backend.sh
```

The other backend checks:

```bash
(cd backend && uv run mypy && uv run ruff check && uv run ruff format --check)
```

The web tests need Node.js 22 or newer:

```bash
(cd web && npm ci && npm test)
```

The end-to-end tests need Node.js 22 or newer, and free space for the images of the application.
They use a separate system on port 8090. They do not use your data or your `.env`.

1. Install the test program. The second command downloads a browser.

   ```bash
   (cd e2e && npm ci && npx playwright install chromium)
   (cd web && npm ci)
   ```

   The scan test needs `python3`. It draws a page with a font from `web/node_modules`.

2. Build the images from the current code. Then run the tests.

   ```bash
   docker build -t jnana-graph-backend backend
   docker build -t jnana-graph-web web
   (cd e2e && npm test)
   ```

Each run deletes the containers and the volumes of the project `jnana-e2e`, then makes new ones.
The tests do not use the embedding model.
