# Practice Quiz Builder

A cloud prototype for CSC/DA/AI 410/510 (Fall 2026). Students sign in, paste a lesson, and get a practice quiz. An open-weight model served by a private **vLLM** server on AWS writes the quiz. The students review it and save it for a later study session.

**Video overview:** https://youtu.be/YQWsZz4XFKw

---

## 1. Proposal

**User.** A data analytics student preparing for exams. Their courses (database management, statistics, machine learning, cloud computing) come with dense lecture notes and readings. For example, a student in a database management course who has a week of notes on transactions and concurrency control.

**What they are trying to do.** Test themselves on their own course material before the exam, not just re-read it. Re-reading feels productive but gives no feedback, while answering questions shows what they don't know yet.

**What makes it hard today.** Writing good practice questions from your own notes is slow. Textbook end-of-chapter questions often don't match what the instructor actually covered. General chatbots can write questions, but their answers aren't tied to the student's material. The student can't easily tell whether an answer came from the lesson or was made up. Also, the quiz is lost in a chat history instead of being saved somewhere the student can come back to.

**How this app helps.** The student pastes the lesson text. The model writes N questions. Each question has an **answer** and a **supporting passage copied from the lesson**. The app then checks every quoted passage against the lesson text and marks each one ✓ (found word for word) or ✗ (paraphrased or invented). The student reviews the quiz, edits any weak question, and saves it to their account. Later, from any browser, they sign in and reopen it.

### Example walkthrough

1. The student signs in and pastes three paragraphs of notes on transactions (see [`app/sample_lesson.txt`](app/sample_lesson.txt)). They title it *"CSC442 Week 9: Transactions"* and choose 5 questions.
2. The app sends the lesson to the vLLM server. A few seconds to a minute later, the result comes back and is saved. For example:
   ```
   Q1. What does the durability property of a transaction guarantee?
   Answer: Committed changes cannot be undone or lost, even after a system failure.
   Supporting passage: "Durability ensures that once transaction changes are committed, they cannot be undone or lost, even in the event of a system failure."
   ```
3. The **source check** box says *"4 of 5 supporting passages appear word for word in your lesson"* and marks the one that does not with ✗. The student looks at that question against their notes, fixes it in the editor, and clicks **Save edits**.
4. The night before the exam, the student signs in again and opens the quiz from **My saved quizzes**. They cover the answers and quiz themselves.

### Cloud resources the workflow depends on

| Resource | Capability it provides | What the user would lose without it |
|---|---|---|
| **EC2 instance** (m7i-flex.large, 2 vCPU, 8 GiB, free-tier eligible) | Always-on compute that runs the web app, the database and the model server. | Students would have to install and run a language model on their own laptops. That means a multi-GB download, enough RAM, and a supported CPU. Many student laptops and tablets can't do it, and nothing would work from a phone or a lab computer. |
| **vLLM server with an open-weight model** (`Qwen/Qwen2.5-0.5B-Instruct`) on that instance | An OpenAI-compatible chat endpoint. vLLM batches requests from several students together, and the model weights stay on the server. | Every student would need their own model setup. Using a commercial API instead would mean sending course notes to a third party and paying per call. |
| **PostgreSQL** on an EBS volume (Docker volume `pgdata`) | Accounts, sessions and saved quizzes that survive app restarts and reboots, available from any device. | Quizzes would live in one browser or one laptop. A student couldn't study from another machine, and a lost laptop would mean lost work. |
| **VPC security group** | Only port 80 (web) is open to the internet. SSH is open only to the developer's IP. The model and database ports are never exposed. | Without it, the model endpoint could be called directly by anyone, bypassing accounts. |

---

## 2. Architecture

```mermaid
flowchart LR
    subgraph Internet
      B1[Student browser]
      B2[Admin browser]
    end
    subgraph AWS["AWS · one VPC · EC2 m7i-flex.large (Ubuntu 24.04)"]
      SG{{"Security group<br/>inbound: 80/tcp from anywhere<br/>22/tcp from developer IP only"}}
      subgraph Docker["Docker Compose · internal network 'backend'"]
        W["web<br/>Flask + Gunicorn<br/>container :8000 → host :80<br/>(sign-in, sessions, admin role,<br/>ownership checks)"]
        V["vllm<br/>vLLM CPU · Qwen2.5-0.5B-Instruct<br/>:8000 /v1/chat/completions<br/>API key required · NO host port"]
        D[("db<br/>PostgreSQL 16<br/>:5432 · NO host port<br/>volume: pgdata")]
      end
    end
    B1 -- "HTTP :80<br/>/login /generate /quizzes/&lt;id&gt;" --> SG --> W
    B2 -- "HTTP :80<br/>/admin/users" --> SG
    W -- "POST /v1/chat/completions<br/>Bearer VLLM_API_KEY" --> V
    W -- "SQL (psycopg)" --> D
```

**Request trace (generate a quiz):**
1. The browser sends `POST http://<public-ip>/generate` with the `qb_session` cookie. Port 80 is the only port open to the internet.
2. The **web** container hashes the cookie token and looks it up in `sessions JOIN users`. If there's no row (logged out, expired or deleted user), it returns **401**.
3. **web** calls `POST http://vllm:8000/v1/chat/completions` on the internal Docker network, with a bearer API key. It times the call and logs one `llm_call` line with the model, token counts and elapsed time.
4. **vllm** runs Qwen2.5-0.5B-Instruct on the CPU and returns the quiz text and token usage.
5. **web** inserts the quiz into **db** (`quizzes.owner_id = current user`) and redirects to `/quizzes/<id>`.
6. `GET /quizzes/<id>` runs `SELECT … WHERE id = %s AND owner_id = %s`. Another user's quiz returns **404**, just like a missing one.

**Endpoints a user can reach:** only `http://<public-ip>/` (port 80), which serves these routes:
- `/login`
- `/logout`
- `/`
- `/generate`
- `/quizzes/<id>`
- `/admin/users` (admin only)
- `/healthz`

The vLLM port (8000) and PostgreSQL port (5432) are not published on the host, and the security group doesn't allow them either.

### Security design choices
- **Passwords** are stored as salted hashes (Werkzeug `scrypt`). There is no email and no self-registration.
- **Sessions are server-side.** The cookie is a random 256-bit token, and only its SHA-256 is stored in the `sessions` table.
  - Logout deletes the row, so even a copied cookie stops working.
  - Deleting a user cascades to their sessions and quizzes, so an existing browser session loses access on its next request.
- **The admin role is enforced on the server.** The `admin_required` decorator checks `role = 'admin'` on every account-management route and returns **403** otherwise. Hiding the button in the page isn't the protection.
- **There can only be one admin.** The setup command refuses to create a second admin, and the database enforces this too with a partial unique index (`users_single_admin`).
- **No secrets in git.** Secrets live in `.env` on the EC2 host, which is git-ignored. The repo only has [`.env.example`](.env.example) with placeholders.

---

## 3. Deploy and run

### 3.1 Launch the EC2 instance (AWS console)
1. **EC2 → Launch instance.**
   - Name: `quizbuilder`
   - AMI: **Ubuntu Server 24.04 LTS (x86_64)**
   - Instance type: **m7i-flex.large**. It's free-tier eligible for accounts created on or after 15 July 2025. It has AVX-512, which the vLLM CPU image needs.
2. **Key pair:** create one, for example `quizbuilder-key`, and download the `.pem` file. Keep it out of the repo.
3. **Network settings:** create a security group with two rules:
   - **SSH, port 22, source *My IP***
   - **HTTP, port 80, source *Anywhere*** (or your IP while testing)

   Do **not** add 8000 or 5432.
4. **Storage:** 30 GiB gp3 (the free-tier maximum). The vLLM image and model weights need about 10 GiB.
5. Launch, then copy the instance's **Public IPv4 address**.

### 3.2 Set up the host
```bash
ssh -i quizbuilder-key.pem ubuntu@<PUBLIC_IP>
git clone https://github.com/Tesfishabe/practice-quiz-builder.git quizbuilder
cd quizbuilder
bash scripts/ec2-setup.sh       # installs Docker, adds swap, creates .env with random secrets
exit                            # log out so the docker group applies
ssh -i quizbuilder-key.pem ubuntu@<PUBLIC_IP>
cd quizbuilder
```
`.env` settings, all generated by the setup script. To set them by hand, copy `.env.example`:

| Setting | Meaning |
|---|---|
| `POSTGRES_PASSWORD=<random-db-password>` | Database password (internal only) |
| `VLLM_API_KEY=<random-vllm-api-key>` | Shared key between the web app and vLLM |
| `FLASK_SECRET_KEY=<random-flask-secret>` | Signs flash messages |
| `MODEL_NAME=Qwen/Qwen2.5-0.5B-Instruct` | Open-weight model vLLM serves |
| `VLLM_IMAGE=vllm/vllm-openai-cpu:latest-x86_64` | Official vLLM CPU image |

### 3.3 Deploy the model, database and app
```bash
docker compose up -d --build
docker compose logs -f vllm      # wait for "Application startup complete" (first start: several minutes,
                                 # it pulls the image and downloads the model). Ctrl+C to stop following.
docker compose ps                # db and vllm should be "healthy", web "running"
```

### 3.4 Initialize the database and create the admin (one time)
```bash
docker compose exec web python manage.py init-db
docker compose exec web python manage.py create-admin
```
`create-admin` prompts for the admin username and password, then stores the account with role `admin` and a hashed password. If an admin already exists, it says so and exits without changing anything.

### 3.5 Run the workflow
1. Open `http://<PUBLIC_IP>/` and sign in as the admin. Go to **Manage users** and create a regular user.
2. In a **private/incognito window**, which is a separate browser session, sign in as that user.
3. Paste a lesson, click **Generate & save quiz**, review the source check, edit if needed, and save.
4. Log out. Submitting new input now redirects to the sign-in page, or returns 401.
5. Restart the app with `docker compose restart web`. Sign in again and open the quiz from **My saved quizzes**.
6. As the regular user, try to open `http://<PUBLIC_IP>/admin/users`. The server answers **403**.
7. As the admin, delete the user. The user's open window loses access, and logging in with the same credentials fails.

### 3.6 Automated checks and measurement
```bash
bash scripts/verify.sh                                   # every check in section 4; writes results/verify-*.md
docker compose exec web python bench.py 1 4 8            # throughput at 1, 4 and 8 concurrent requests
docker compose logs web | grep llm_call | tail -3        # request trace lines
```
Prove the backends are private by running this **from your laptop**, not the server:
```bash
curl --max-time 5 http://<PUBLIC_IP>:8000/v1/models     # times out: vLLM is not reachable
curl --max-time 5 http://<PUBLIC_IP>:5432               # times out: PostgreSQL is not reachable
```

### 3.7 Shut down (stop charges)
```bash
docker compose down              # stops containers (add -v to also delete the database and model cache)
```
Then, in the **EC2 console**, pick one:
- **Instance state → Stop.** No compute charges while it's stopped. The 30 GiB volume remains.
- **Instance state → Terminate.** Deletes the instance and its volume, so nothing keeps running.

Also check **EC2 → Elastic IPs** (none are used by this project) and the **Billing → Free Tier** page.

---

## 4. Deployment check results

Tested on **11 December 2026** on the deployed system:
- EC2 **m7i-flex.large** in us-east-1 (2 vCPU, 7.6 GiB RAM), Ubuntu 24.04
- vLLM **0.35.0** (CPU image)
- Public IP `54.198.2.127` at the time of testing

### Automated checks: 21 passed, 0 failed

`bash scripts/verify.sh` ran on the EC2 host against the live app. It used a separate cookie jar for each "browser session" and a fresh test user. The full report is in [`results/verify-20261211-074210.md`](results/verify-20261211-074210.md).

| Check | Expected | Actual | Result |
|---|---|---|---|
| Admin login | 302 | 302 | PASS |
| Admin creates regular user | 302 | 302 | PASS |
| Regular user login (separate session) | 302 | 302 | PASS |
| Regular user generates + saves quiz | 302 → `/quizzes/2` | 302 | PASS |
| Saved quiz is readable by its owner | 200 | 200 | PASS |
| Admin (not the owner) cannot read that quiz | 404 | 404 | PASS |
| Regular user logout | 302 | 302 | PASS |
| Generate after logout (no session) | 401 | 401 | PASS |
| Generate replaying the logged-out session token | 401 | 401 | PASS |
| App restarted (`docker compose restart web`) and healthy | 200 | 200 | PASS |
| Regular user logs in again after restart | 302 | 302 | PASS |
| Saved quiz retrieved after restart | 200 | 200 | PASS |
| Regular user `POST /admin/users` (create account) | 403 | 403 | PASS |
| User count unchanged (2 before, 2 after) | 2 | 2 | PASS |
| Regular user `POST /admin/users/3/delete` | 403 | 403 | PASS |
| Admin deletes regular user (id 3) | 302 | 302 | PASS |
| Deleted user's existing session requests saved quiz | 302 to login | 302 | PASS |
| Deleted user's existing session tries to generate | 401 | 401 | PASS |
| Fresh login with deleted credentials | 401 | 401 | PASS |
| vLLM has no published host port | none | none | PASS |
| PostgreSQL has no published host port | none | none | PASS |

**From outside AWS (my laptop, over the internet):**

| Port | What it is | Result |
|---|---|---|
| 80 | website | OPEN |
| 8000 | vLLM | no response (`curl http://54.198.2.127:8000/v1/models` timed out, exit 28) |
| 5432 | PostgreSQL | no response |

So only the web app can be reached publicly.

**Admin setup command:**
- `docker compose exec web python manage.py create-admin` first rejected a short password.
- It then created admin `tesfish`.
- Run a second time, it printed `An admin account already exists ('tesfish'). Nothing was changed.`

**Manual browser run:** the same workflow was also done by hand in two browser windows, a normal one for the admin and an incognito one for the regular user. Highlights:
- The regular user opening `/admin/users` got a **403** page.
- After the admin deleted the user, the open incognito window was sent to sign-in, and logging in again gave "Wrong username or password."

Before deploying, the same flow was tested locally with a real PostgreSQL and a stub model server (28/28 checks passed).

### Operational measurement: one traced request

**What was measured:** the time inside the web container from sending `POST http://vllm:8000/v1/chat/completions` to receiving the full response. Responses are not streamed, so this includes generating every token. The request was 5 questions on the 1,683-character sample lesson, which is 410 prompt tokens. This is the `llm_call` line the app logged for the quiz created during `verify.sh`:

```
web-1 | 2026-12-11 07:43:30,205 INFO quizbuilder.llm llm_call {"user_id": 3, "model": "Qwen/Qwen2.5-0.5B-Instruct",
  "endpoint": "http://vllm:8000/v1/chat/completions", "questions_requested": 5, "lesson_chars": 1683,
  "elapsed_ms": 79799, "prompt_tokens": 410, "completion_tokens": 447, "tokens_per_second": 5.6}
```

**Observation:** one quiz took **79.8 s** to write 447 tokens, about **5.6 output tokens per second** on 2 CPU cores. Other single requests during testing took:

| Request | Time | Tokens |
|---|---|---|
| 3 questions | 36.7 s | 206 |
| First browser quiz | 46.2 s | 266 |

That's a steady rate of about 5.6 tokens/s, so the wait grows with the length of the answer.

### Throughput under concurrent load (`bench.py`)

Each level sends N identical 3-question requests at the same moment, from the web container to vLLM:

| Concurrent requests | Mean latency (s) | Max latency (s) | Wall time (s) | Output tokens | Tokens/s |
|---|---|---|---|---|---|
| 1 | 41.6 | 41.6 | 41.6 | 239 | 5.7 |
| 4 | 37.4 | 47.9 | 47.9 | 802 | 16.7 |
| 8 | 36.3 | 62.0 | 62.0 | 1532 | 24.7 |

Memory use measured right after the test (`docker stats`):

| Container | Memory |
|---|---|
| vllm | 5.9 GiB |
| web | 77 MiB |
| db | 34 MiB |
| **Instance total** | **7.6 GiB** |

### Design decision: what limits throughput first?

**The vLLM server on 2 CPU cores is the bottleneck.** The web app and the database are nowhere near their limits. The evidence:

- **Model compute dominates every request.** A request spends about 40–80 s inside vLLM. The Flask handler, session lookup and PostgreSQL insert take milliseconds, and those containers use only 77 MiB and 34 MiB of memory.
- **vLLM's batching helps, but less and less.**
  - Going from 1 to 8 simultaneous requests raised total throughput from 5.7 to **24.7 tokens/s**, about 4.3×.
  - The slowest of the 8 requests waited **62 s instead of 42 s**.
  - Doubling from 4 to 8 requests added only 1.5× throughput, so the 2 cores are close to saturated.
- **What 20× the requests would do.** Twenty times the single-user load is about 20 students pressing *Generate* at once.
  1. The first thing to hit a limit is the app's own concurrency: Gunicorn runs 2 workers × 4 threads, so it serves **8 requests at a time**. The other 12 wait in the socket queue.
  2. The real ceiling is behind that: vLLM's CPU throughput is likely to level off at roughly 25–30 tokens/s. Each quiz needs about 450 tokens, so a batch of 20 would take on the order of 5–6 minutes. Many students would wait minutes, and some could hit the 300 s request timeout.
  3. Memory is the next limit. vLLM already holds 5.9 of the 7.6 GiB for the weights and its 2 GiB KV cache, so there is no room for a larger model or a bigger batch.

This is why the design keeps vLLM **behind the app on a private network**. The model can then move to its own larger or GPU instance without changing anything users see. The order I would scale in:
1. Move vLLM to a GPU instance as a separate private host. The app only needs a new `VLLM_BASE_URL`.
2. Stream tokens, so students see progress instead of a minute-long blank wait.
3. Put generation on a job queue, so waiting requests don't tie up web threads.

The database would stay a small, cheap component throughout. Each quiz is one row of a few KB.

---

## 5. Repository layout
| Path | Purpose |
|---|---|
| `app/app.py` | Routes, session authentication, admin-role and ownership checks |
| `app/db.py` | PostgreSQL pool and schema (users, sessions, quizzes) |
| `app/llm.py` | vLLM client (OpenAI-compatible), prompt, timing log, source check |
| `app/manage.py` | `init-db` and `create-admin` setup commands |
| `app/bench.py` | Concurrency and throughput measurement |
| `app/templates/`, `app/static/` | Web frontend |
| `docker-compose.yml` | web, vllm and db services; only web publishes a port |
| `scripts/ec2-setup.sh` | Host setup (Docker, swap, `.env`) |
| `scripts/verify.sh` | Automated deployment checks and report |

## 6. Known limitations
- **Plain HTTP.** Passwords cross the network unencrypted. For real use, put HTTPS in front (an ALB with ACM, or Caddy with a domain) and set `COOKIE_SECURE=1`.
- **A 0.5B model sometimes paraphrases or gives weak questions.** The source check makes that visible, and a larger model would need more RAM or a GPU.
- **All three services share one instance** to stay within the free tier. In production, vLLM and the database would be separate private hosts or services (for example RDS).
- **No CSRF tokens.** The prototype relies on `SameSite=Lax` cookies.

## 7. AI use disclosure
I used **Claude (Anthropic) in Claude Code** to help choose the project idea, write the Flask application, Docker Compose configuration, setup and verification scripts, and to draft this README. I reviewed the code and deployed it myself on AWS. I ran the checks and measurements and recorded the results in section 4.
