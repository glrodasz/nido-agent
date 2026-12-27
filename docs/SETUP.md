# Setup: Google Cloud, Firebase and GitHub Actions

How to get Nido running at `https://<project>.web.app` for your family. Everything is
reproducible: `infra/bootstrap.sh` is idempotent and `.github/workflows/deploy.yml` does the rest.

```
Browser ── https://<project>.web.app ──► Firebase Hosting (static Astro build, web/dist)
   │  Google sign-in (Firebase Auth)          │  /api/** rewrite
   │                                          ▼
   └── Authorization: Bearer <ID token> ──► Cloud Run service nido-api (europe-north1)
                                              │  checks the token and daily family quotas
                                              ├─► Firestore: families/, watchlist/, cache/
                                              ├─► TMDB, OMDb (keys from Secret Manager)
                                              └─► Gemini API (free tier key, chat only)
```

| Workflow | When | What |
|---|---|---|
| `ci.yml` | every push and pull request | ruff, pytest, web `astro check` + vitest + build, `docker build` |
| `deploy.yml` | push to `main` touching code, web or deploy files; or manual from `main` | build and push the image, `gcloud run deploy nido-api`, build the web app, `firebase deploy` (hosting + Firestore rules) |

## 1. Create the project

1. In the [Google Cloud console](https://console.cloud.google.com/projectcreate) create a project
   (or pick one) and **link a billing account**. Cloud Run and Secret Manager require billing even
   when usage stays inside the free tier; step 2 adds a budget and a kill switch.
2. In the [Firebase console](https://console.firebase.google.com/) choose **Add project** and
   select that Google Cloud project. Analytics is not needed.
3. Firebase console > **Build > Authentication > Get started > Sign-in method > Google > Enable**.
4. Firebase console > **Project settings > Your apps > Web (`</>`)**: register an app (no Hosting
   checkbox needed). Note `apiKey`, `authDomain` and `appId`. They are public identifiers, not
   secrets.

## 2. Bootstrap Google Cloud

In [Cloud Shell](https://shell.cloud.google.com/) (it has `gcloud` and `gh`):

```bash
git clone https://github.com/glrodasz/nido-agent.git && cd nido-agent
# Optional: the keys are stored in Secret Manager on the first run.
export TMDB_API_TOKEN=... OMDB_API_KEY=... GOOGLE_API_KEY=...
PROJECT_ID=my-project ./infra/bootstrap.sh
# A billing account in SEK (or any currency other than USD/EUR/GBP/CHF) needs an amount:
PROJECT_ID=my-project BUDGET_AMOUNT=50 ./infra/bootstrap.sh
```

| Variable | Default | Purpose |
|---|---|---|
| `PROJECT_ID` | (required) | Google Cloud project |
| `REGION` | `europe-north1` | Cloud Run, Artifact Registry |
| `FIRESTORE_LOCATION` | `$REGION` | Firestore database location (cannot change later) |
| `BUDGET_AMOUNT` | 5 in USD, EUR, GBP or CHF | monthly budget in the billing account's currency |
| `BILLING_CAP` | `1` | `1` = unlink billing when the budget is spent; `0` = email alerts only |
| `BILLING_CAP_REGION` | `europe-west1` | Workflows and Eventarc region for the kill switch |
| `GITHUB_REPO` / `GITHUB_BRANCH` | `glrodasz/nido-agent` / `main` | the only repo and branch Workload Identity Federation trusts |

What it creates:

| Resource | Detail |
|---|---|
| Firestore `(default)` | native mode; TTL policy on `cache.expire_at` |
| Artifact Registry `nido` | Docker, keeps the 5 most recent images |
| Secrets `nido-tmdb-token`, `nido-omdb-key`, `nido-gemini-key`, `nido-streaming-key` | values from the environment on first run only |
| `nido-api@` | Cloud Run identity: `datastore.user`, `logging.logWriter`, `secretAccessor` on the four secrets |
| `nido-github@` | deploys: `artifactregistry.writer`, `run.developer`, `firebasehosting.admin`, `firebaserules.admin`, `serviceUsageConsumer`, `serviceAccountUser` on `nido-api`, `secretmanager.viewer` on the secrets |
| Workload Identity Federation | pool and provider `github`, restricted to `glrodasz/nido-agent` on `main` |
| Cloud Run `nido-api` | placeholder image until the first deploy; public invoker (see below), max 1 instance |
| Budget + kill switch | as in haggler-agent: Pub/Sub topic `nido-budget`, workflow and Eventarc trigger `nido-billing-cap` |

No service account keys are created: GitHub Actions uses short-lived OIDC tokens.

**Why the Cloud Run service is public.** Firebase Hosting forwards `/api/**` without credentials,
so the service must accept unauthenticated calls. The app itself rejects every request without a
valid Firebase ID token for this project from a verified email, except `/api/health` and
`/api/config`. Every verified Google account starts a family of its own on first sign-in, and an
invite link that a family member made in the Family tab (single use, valid 7 days) moves it into
that family. Searches and Ask Nido turns are capped per family per day (see Cost guard); families
whose owner is in `NIDO_ALLOWED_EMAILS` have no cap.

Add a missing key later with:

```bash
printf %s "$GOOGLE_API_KEY" | gcloud secrets versions add nido-gemini-key --data-file=- --project my-project
```

## 3. GitHub repository variables

Settings > Secrets and variables > Actions > **Variables** (none of these is a credential). The
bootstrap prints the `gh variable set` commands with the values filled in.

| Variable | Example |
|---|---|
| `GCP_PROJECT_ID` | `my-project` |
| `GCP_REGION` | `europe-north1` |
| `GCP_WIF_PROVIDER` | `projects/123/locations/global/workloadIdentityPools/github/providers/github` |
| `GCP_GITHUB_SA` | `nido-github@my-project.iam.gserviceaccount.com` |
| `GCP_API_SA` | `nido-api@my-project.iam.gserviceaccount.com` |
| `AR_REPOSITORY` | `nido` |
| `NIDO_ALLOWED_EMAILS` | `you@gmail.com` (families these emails own have no daily quota) |
| `FIREBASE_API_KEY` | from step 1.4 |
| `FIREBASE_AUTH_DOMAIN` | `my-project.firebaseapp.com` |
| `FIREBASE_APP_ID` | `1:123:web:abc` |
| `SITE_URL` | optional custom domain, `https://nido.example.com` (see [Custom domain](#custom-domain)) |
| `NIDO_MODEL`, `NIDO_FALLBACK_MODEL`, `NIDO_REGIONS`, `NIDO_MAX_CHAT_TURNS_PER_DAY`, `NIDO_MAX_SEARCHES_PER_DAY`, `NIDO_MAX_DAILY_BUILDS_PER_DAY`, `NIDO_GLOBAL_CHAT_TURNS_PER_DAY`, `NIDO_GLOBAL_SEARCHES_PER_DAY`, `NIDO_GLOBAL_RELATED_PER_DAY`, `NIDO_GLOBAL_DETAILS_PER_DAY`, `NIDO_GLOBAL_DAILY_BUILDS_PER_DAY`, `NIDO_MAX_REQUESTS_PER_MINUTE` | optional overrides of the defaults in `src/nido/config.py` (`NIDO_FALLBACK_MODEL=none` turns the fallback off) |

Until they are all set, `deploy.yml` only leaves a notice.

## 4. Deploy

Merge to `main` or run **Actions > deploy > Run workflow** on `main`. The summary links the app.
Sign in with an allowed Google account and fill in the family profile. To share it, open the
Family tab, press **Invite someone** and send the link: whoever opens it and signs in with Google
joins your family and sees the same profile, watchlist and marks.

## One address

Firebase Hosting always serves the site on `<project>.web.app` and `<project>.firebaseapp.com`;
neither can be switched off. Every page starts with a small script that sends a visitor on a
default domain to the same path on the canonical address: `SITE_URL` when set, otherwise
`https://<project>.web.app`. Firebase's own `/__/` paths (the Google sign-in handler) are left
alone. It is a redirect for people, not an access control: the API answers on every Hosting
domain, and sign-in tokens are what protect it.

## Custom domain

Do these in order; the app keeps working on `<project>.web.app` until the last step.

1. Firebase console > **Hosting > Add custom domain**: enter the domain (for example
   `nido.example.com`), leave "redirect" unchecked, and add the DNS records it shows at your DNS
   provider. Wait until the domain shows **Connected** (certificate issued; minutes to hours).
2. Firebase console > **Authentication > Settings > Authorized domains > Add domain**: the same
   domain.
3. Google Cloud console > **APIs & Services > Credentials** > OAuth client "Web client (auto
   created by Google Service)" > **Authorized redirect URIs**: add
   `https://nido.example.com/__/auth/handler`. Keep the existing ones.
4. Set the repository variables `SITE_URL=https://nido.example.com` and
   `FIREBASE_AUTH_DOMAIN=nido.example.com`, then run **Actions > deploy > Run workflow** on `main`.

From then on both default domains redirect to the custom one. Sign-in is per address, so each
person signs in once more on the new domain; profiles and watchlists are unchanged.

## Running it locally

```bash
uv sync && cp .env.example .env     # TMDB_API_TOKEN, OMDB_API_KEY, optional GOOGLE_API_KEY
uv run nido serve                   # API on http://127.0.0.1:8080, no sign-in, memory store
cd web && npm install && npm run dev  # web app on http://localhost:4321, /api proxied to 8080
```

Or one origin: `(cd web && npm run build) && NIDO_WEB_DIR=web/dist uv run nido serve`.

Without `GOOGLE_API_KEY` the chat box is hidden and the filter search still works.

## Cost guard

- Cloud Run scales to zero, runs at most one instance, and bills only while a request runs.
- Each chat turn is capped at `NIDO_MAX_LLM_CALLS` model calls. Each family (all its members
  together) gets `NIDO_MAX_CHAT_TURNS_PER_DAY` Ask Nido turns (default 40) and
  `NIDO_MAX_SEARCHES_PER_DAY` searches (default 150) per UTC day, counted in Firestore so a
  restart does not reset them. Families whose owner is on `NIDO_ALLOWED_EMAILS` have no limit
  and see today's usage instead. The filter search never calls the model.
- Today's picks are free, but a family gets at most `NIDO_MAX_DAILY_BUILDS_PER_DAY` builds a day
  (default 10, two searches each). Past that the page shows the newest picks of the last two days
  that suit the youngest child's age now, or none.
- Any Google account can start a family, so all families outside `NIDO_ALLOWED_EMAILS` also share
  a daily cap per kind: `NIDO_GLOBAL_CHAT_TURNS_PER_DAY` (200), `NIDO_GLOBAL_SEARCHES_PER_DAY`
  (500), `NIDO_GLOBAL_RELATED_PER_DAY` and `NIDO_GLOBAL_DETAILS_PER_DAY` (1,000 each) and
  `NIDO_GLOBAL_DAILY_BUILDS_PER_DAY` (100). `0` turns that kind off for them.
- One person gets `NIDO_MAX_REQUESTS_PER_MINUTE` (default 30) searches, questions, cards and
  related lists a minute, counted in memory. Accounts on `NIDO_ALLOWED_EMAILS` are exempt.
- TMDB details are cached for a day and IMDb scores for a week in Firestore, so repeated searches
  do not spend the OMDb free quota.
- The budget sends emails at 50, 90 and 100 % and the kill switch unlinks billing at 100 %.
  Billing data lags by hours, so spend can overshoot slightly before it fires.

Free-tier limits change; check the current Cloud Run, Firestore and Gemini API quotas before
relying on them.

### Billing kill switch

`infra/billing_cap.yaml` runs on every budget notification and, once the month's actual cost
reaches the budget, sets the project's billing account to none. Every paid service stops,
including Cloud Run. Forecasts never trigger it.

### Recovering from the kill switch

Billing > Account management > **Link a billing account** for the project, then re-run the
`deploy` workflow. Firestore data and secrets survive a short outage, but Google may delete
resources of a project left without billing for long, so relink soon.
