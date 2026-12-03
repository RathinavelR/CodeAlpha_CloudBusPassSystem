# CodeAlpha_CloudBusPassSystem

**Task 3: Cloud-Based Bus Pass System** — CodeAlpha Cloud Computing Internship.

## Key Features
- **Prevent Incorrect Pricing (`app/pass_service.py`)**: Authoritative server-side fare computation based on route base fare, pass tier multipliers, and verified promo codes. Rejects forged client quotes.
- **Prevent Ticket Theft & Cloning (`app/pass_service.py`)**: Every pass is signed with HMAC-SHA256 + unique validation nonce; single-ride passes are marked `USED` upon scan to block replay/cloning.
- **Prevent Ticket Loss (`app/main.py`)**: Persistent cloud database storage with `/api/passes/recover` lookup by passenger email or pass code.
- **Dynamic Server Provisioning & Reliability (`app/autoscaler.py` & `k8s/`)**:
  - In-app dynamic auto-scaler + least-connections load balancer scaling between 2 and 10 nodes on traffic spikes, with automatic failover.
  - Real cloud autoscaling manifests included: `k8s/deployment.yaml`, `k8s/hpa.yaml`, `render.yaml`, and `Dockerfile`.

## Run Locally
```bash
pip install -r requirements.txt
python -m uvicorn app.main:app --reload --port 8003
```
Open `http://127.0.0.1:8003` in your browser.

## Run Tests
```bash
python -m pytest -v
```
