# CI/CD setup: GitHub Actions → AWS S3 → EC2

This guide sets up the pipeline in `.github/workflows/ci-cd.yml`:

```
git push → 1. Security scan → 2. Unit tests → 3. Build zip → 4. Upload to S3 → 5. Deploy to EC2 → 6. Verify production
```

Do the parts in this order: **A (AWS) → B (GitHub) → C (first run)**. It takes about 30–45 minutes the first time.

Use one AWS region for everything. This guide uses **ap-south-1 (Mumbai)**; pick another if you prefer, but use the same one everywhere.

---

## A. AWS setup

### A1. Create the S3 bucket (stores the builds)

1. AWS Console → **S3** → **Create bucket**.
2. **Bucket name:** something unique, e.g. `snapresize-builds-laiba-2026`. Write it down.
3. **Region:** `ap-south-1`.
4. Leave **Block all public access** turned **on**.
5. **Bucket Versioning:** **Enable**.
6. **Create bucket**.

### A2. Create the IAM role for the server (lets EC2 download builds from S3)

1. AWS Console → **IAM** → **Roles** → **Create role**.
2. **Trusted entity:** AWS service → **EC2** → Next.
3. Search and tick **AmazonS3ReadOnlyAccess** → Next.
4. **Role name:** `snapresize-ec2-role` → **Create role**.

### A3. Create the IAM user for GitHub Actions (lets the pipeline upload to S3)

1. IAM → **Policies** → **Create policy** → **JSON** tab, paste this and replace `YOUR-BUCKET-NAME` (two places):

   ```json
   {
     "Version": "2012-10-17",
     "Statement": [
       {
         "Effect": "Allow",
         "Action": ["s3:PutObject"],
         "Resource": "arn:aws:s3:::YOUR-BUCKET-NAME/builds/*"
       },
       {
         "Effect": "Allow",
         "Action": ["s3:ListBucket"],
         "Resource": "arn:aws:s3:::YOUR-BUCKET-NAME"
       }
     ]
   }
   ```
2. Next → **Policy name:** `snapresize-github-upload` → **Create policy**.
3. IAM → **Users** → **Create user** → name `github-actions-snapresize` → Next.
4. **Attach policies directly** → tick `snapresize-github-upload` → Next → **Create user**.
5. Open the user → **Security credentials** → **Create access key** → choose **Third-party service** (tick the confirmation) → Next → **Create access key**.
6. Copy the **Access key ID** and **Secret access key** now (the secret is shown only once).

This user can only upload into the `builds/` folder of your bucket, nothing else.

### A4. Create a key pair (for SSH into the server)

1. AWS Console → **EC2** → **Key pairs** → **Create key pair**.
2. **Name:** `snapresize-key`, **Type:** RSA, **Format:** `.pem` → **Create**.
3. A file `snapresize-key.pem` downloads. Keep it safe; GitHub will need its contents.

### A5. Launch the EC2 server

1. EC2 → **Instances** → **Launch instances**.
2. **Name:** `snapresize-prod`.
3. **Image:** **Ubuntu Server 24.04 LTS** (free tier eligible).
4. **Instance type:** `t3.micro` (or `t2.micro`, whichever says *Free tier eligible*).
5. **Key pair:** `snapresize-key`.
6. **Network settings** → **Create security group**, and tick:
   - **Allow SSH traffic from: Anywhere** (GitHub Actions connects from changing addresses; login still needs your key)
   - **Allow HTTP traffic from the internet**
7. **Storage:** 20 GiB gp3.
8. **Advanced details** → **IAM instance profile:** `snapresize-ec2-role`.
9. **Launch instance**.
10. Open the instance and copy its **Public IPv4 address** (e.g. `13.233.10.20`).

### A6. Prepare the server (once)

1. Select the instance → **Connect** → **EC2 Instance Connect** → **Connect**. A terminal opens in the browser.
2. Create the setup script: run `nano setup-ec2.sh`, paste the contents of `deploy/setup-ec2.sh` from this project, then press **Ctrl+O**, **Enter**, **Ctrl+X**.
3. Run it:
   ```bash
   bash setup-ec2.sh
   ```
4. At the end you should see Docker, Docker Compose and AWS CLI versions, and **"OK: S3 access works"**.
   If it says S3 access failed, check that the instance has the `snapresize-ec2-role` (Actions → Security → Modify IAM role).

---

## B. GitHub setup

### B1. Create the repository and push the code

1. On github.com → **New repository** → name `snapresize` → **Public** (CodeQL is free for public repos) → **Create** (don't add a README).
2. On your laptop, open PowerShell in the `snapresize` folder (install **Git for Windows** first if `git` isn't found):
   ```powershell
   git init
   git add .
   git commit -m "SnapResize with CI/CD pipeline"
   git branch -M main
   git remote add origin https://github.com/YOUR-USERNAME/snapresize.git
   ```
   Don't push yet: add the secrets first (B2), or the first run will fail at the S3 step.

### B2. Add secrets and the server address

Repository → **Settings** → **Secrets and variables** → **Actions**.

**Secrets** tab → **New repository secret**, one at a time:

| Name | Value |
| --- | --- |
| `AWS_ACCESS_KEY_ID` | Access key ID from A3 |
| `AWS_SECRET_ACCESS_KEY` | Secret access key from A3 |
| `AWS_REGION` | `ap-south-1` |
| `S3_BUCKET` | Your bucket name from A1 |
| `EC2_USER` | `ubuntu` |
| `EC2_SSH_KEY` | The **whole** contents of `snapresize-key.pem` (open it in Notepad and copy everything, including the `-----BEGIN` and `-----END` lines) |

**Variables** tab → **New repository variable**:

| Name | Value |
| --- | --- |
| `EC2_HOST` | The server's public IPv4 address from A5 |

`EC2_HOST` is a variable, not a secret, so the live link shows in the pipeline (an IP address isn't secret).

---

## C. First run

1. Push:
   ```powershell
   git push -u origin main
   ```
2. On GitHub, open the **Actions** tab → **CI/CD**. You'll see the 6 jobs run in order.
   The first deploy takes 5–8 minutes (the server builds the Docker images); later deploys take 2–4 minutes.
3. When **6. Verify production** is green, open `http://YOUR-EC2-IP`. The header shows the version, e.g. **v1.0.1**.
4. In the **S3** console, open your bucket → `builds/` to see `build-v1.0.1.zip` and `latest.zip`.

---

## D. The demo (what to record, max 2 minutes)

1. Show the live site with its current version (e.g. **v1.0.1**).
2. Make a visible change, e.g. in `app/static/index.html` change
   `Upload photos and get lightweight 200 px thumbnails` to `Upload photos and get thumbnails in seconds`.
3. Commit and push:
   ```powershell
   git commit -am "Change the tagline"
   git push
   ```
4. Show the **Actions** tab: security scan → unit tests → build → S3 → deploy → verify (fast-forward the waiting).
5. Show the new `build-v1.0.2.zip` in **S3**.
6. Refresh the live site: the new tagline and **v1.0.2**.
7. Optional: break a test (e.g. change `"v-test"` to `"wrong"` in `tests/test_app.py`), push, and show the pipeline stopping at **2. Unit tests** with nothing deployed. Then undo it.

---

## E. Troubleshooting

| Problem | Fix |
| --- | --- |
| Deploy: `dial tcp ...:22: i/o timeout` | Security group must allow SSH (port 22) from Anywhere; check `EC2_HOST` is the current public IP |
| Deploy: `ssh: handshake failed` / `unable to authenticate` | `EC2_USER` must be `ubuntu`; `EC2_SSH_KEY` must be the complete `.pem` contents |
| Upload: `AccessDenied` | Check the bucket name in `S3_BUCKET` and in the policy JSON (A3) |
| Deploy: `aws: command not found` or S3 `AccessDenied` on the server | Run `setup-ec2.sh` (A6) and attach `snapresize-ec2-role` to the instance |
| Verify fails, site doesn't open | Security group must allow HTTP (port 80); on the server run `sudo docker compose -f /opt/snapresize/current/docker-compose.prod.yml --env-file /opt/snapresize/.env logs` |
| Security scan fails on pip-audit | A new vulnerability was published; upgrade that package in `requirements.txt` |
| The IP changed | Stopping and starting the instance gives it a new IP: update the `EC2_HOST` variable |

## F. After grading

Stop the EC2 instance (Instance state → **Stop**) so it doesn't use your free-tier hours, or **Terminate** it to remove it completely. Also delete the IAM access key from A3.
