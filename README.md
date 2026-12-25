# ☁️ CLOUDVAULT — Cloud-Based File Storage & Serverless Processing System

**CloudVault** is an enterprise-grade, AWS-powered cloud file storage, automated metadata extraction, secure sharing, and storage analytics platform built with **Python 3.11+**, **Streamlit**, **Boto3**, **Plotly**, and **AWS Serverless Infrastructure (S3, Lambda, DynamoDB, API Gateway, IAM, CloudFormation)**.

Designed as an engineering portfolio project, CloudVault supports two transparent operating modes:
- **Local Demo Mode (Default):** Runs end-to-end offline using a local disk object store + SQLite database with simulated Lambda/API Gateway triggers—explicitly badged as simulated so you can demo every feature with zero AWS cost.
- **AWS Cloud Mode:** Connects directly to live AWS services via Boto3 (private encrypted S3 bucket, DynamoDB tables, S3 Event Notification -> AWS Lambda processing pipeline, temporary S3 presigned URLs, and API Gateway REST endpoints).

---

## Key Features

### 1. Executive SaaS Dashboard (`1_Dashboard.py`)
- Live KPI cards: total uploaded files, storage consumed & quota percentage, processing success rate & average latency, active presigned shares.
- Interactive Plotly charts: file type distribution donut, storage consumption by category, and quota gauge.
- Recent uploads table and real-time file audit activity feed.

### 2. Multi-File Upload & Validation (`3_Upload_Files.py`)
- Drag-and-drop multi-file uploader supporting **PDF, DOCX, TXT, JPG/JPEG, PNG, CSV, and ZIP**.
- Defense-in-depth validation: extension allowlist, configurable max file size, filename sanitization (anti-traversal), and binary magic-byte verification.
- Per-file & batch upload progress bars, unique UUID file identifiers (`cv-xxxxxxxxxxxx`), AES-256 server-side encryption, and graceful failed-upload handling.

### 3. File Management (`2_My_Files.py`)
- Full-text search across filename, tags, descriptions, and file IDs.
- Filter by file extension and processing status; sort by upload date, file size, or alphabetical order.
- Inline file preview (images, TXT, CSV), extracted JSON metadata inspector, editable tags/descriptions, secure downloads, and confirmed permanent deletion from both S3 and DynamoDB.

### 4. Automated Serverless File Processing (`4_File_Processing.py`)
- Triggered automatically by **Amazon S3 Event Notifications (`s3:ObjectCreated:*`)** invoking **AWS Lambda** (or simulated locally in Demo Mode).
- Extracts:
  - **Images (`JPG`, `PNG`):** dimensions (`width x height`), aspect ratio, megapixels, color mode, format, DPI, EXIF presence.
  - **PDF:** page count, encryption flag, document metadata, sampled word & embedded image counts.
  - **TXT:** line count, word count, character count, encoding, preview snippet.
  - **CSV:** row count, column count, headers, detected delimiter, null cell count.
  - **DOCX:** paragraph count, word count, table count.
  - **ZIP:** archive file count, uncompressed size, compression ratio %, nested extensions, file listing.
  - **All Files:** SHA-256 integrity checksum, MIME type, human-readable size, processing latency.
- Includes batch reprocessing and an interactive **API Gateway Endpoint Console**.

### 5. Secure File Sharing (`5_Shared_Files.py`)
- Generates temporary **Amazon S3 Presigned GET URLs** with configurable expiration times (5 minutes up to 7 days).
- Never exposes AWS credentials or opens public bucket access.
- Audit history with Active/Expired/Revoked tracking and revocation controls.

### 6. Storage Analytics (`6_Analytics.py`)
- Interactive Plotly visualizations: storage quota gauge, storage by category, file type donut, upload activity & volume timeline, file size histogram, and top largest files chart.
- Exportable CSV analytics report.

### 7. Settings, Health Diagnostics & About (`7_Settings.py`, `8_About_Project.py`)
- One-click switching between **Local Demo Mode** and **AWS Cloud Mode**.
- Full connectivity health check across **IAM/STS, S3, DynamoDB, Lambda, and API Gateway**.
- Safe `.env` snippet generator (zero secrets), local demo dataset seeder/reset, and live application log viewer.

---

## AWS Architecture

```
                         ┌──────────────────────────────┐
                         │      End User / Browser      │
                         └──────────────┬───────────────┘
                                        │ HTTPS
                                        ▼
                         ┌──────────────────────────────┐
                         │      Streamlit Frontend      │
                         │   Python Backend (Boto3)     │
                         └───────┬──────────────┬───────┘
                                 │              │
                  Put/Get/Delete │              │ REST API (x-api-key)
                   Presigned URL │              ▼
                                 │   ┌──────────────────────┐
                                 │   │  Amazon API Gateway  │
                                 │   └──────────┬───────────┘
                                 ▼              │ Proxy Invoke
                     ┌───────────────────────┐  │
                     │ Amazon S3 (Private)   │  │
                     │ • BlockPublicAccess   │  │
                     │ • AES-256 Encryption  │  │
                     │ • TLS-Only Policy     │  │
                     └───────────┬───────────┘  │
                                 │              │
                S3 Event Notify  │              │
               (ObjectCreated:*) ▼              ▼
                     ┌──────────────────────────────┐
                     │   AWS Lambda (Python 3.11)   │
                     │  Automated File Processor    │
                     └──────────────┬───────────────┘
                                    │ UpdateItem / PutItem
                                    ▼
                     ┌──────────────────────────────┐
                     │       Amazon DynamoDB        │
                     │ • CloudVaultFiles (+ GSI)    │
                     │ • CloudVaultActivities       │
                     │ • CloudVaultShares (TTL)     │
                     └──────────────────────────────┘
                                    ▲
                                    │
          [AWS IAM Least-Privilege Roles & CloudWatch Logs (14d)]
```

### Role of Each AWS Service

| AWS Service | Role in CloudVault |
|---|---|
| **Amazon S3** | Durable, private object storage for uploaded files. Enforces `BlockPublicAccess`, `AES256` default encryption, TLS-only transport, and emits `ObjectCreated` event notifications on `uploads/`. |
| **AWS Lambda** | Serverless compute running `lambda_functions/file_processor/lambda_function.py`. Automatically parses newly uploaded files to extract metadata and serves API Gateway routes without provisioning servers. |
| **Amazon DynamoDB** | Fast, managed NoSQL database storing structured file metadata (`file_id` PK + `CategoryUploadIndex` GSI), audit activity logs, and auto-expiring share records (via DynamoDB TTL). |
| **Amazon API Gateway** | Managed REST API front door exposing `/health`, `/files`, `/files/{file_id}`, `/files/{file_id}/presign`, and `/files/{file_id}/process` with API key authentication and rate throttling. |
| **AWS IAM** | Enforces least-privilege access via a scoped Lambda Execution Role and a dedicated Client Managed Policy (`StreamlitAppLeastPrivilegePolicy`). No static credentials in source code. |
| **AWS CloudFormation** | Declarative Infrastructure as Code (`infrastructure/cloudformation.yaml`) to provision and tear down the entire stack cleanly and reproducibly. |

---

## Technology Stack

- **Language:** Python 3.11+
- **Frontend:** Streamlit (`1.35+`) with custom SaaS CSS theme
- **Cloud SDK:** Boto3 & Botocore
- **Visualizations:** Plotly & Pandas
- **File Parsing:** Pillow (Images), PyMuPDF / pypdf (PDF), python-docx / OpenXML (DOCX), stdlib `csv` & `zipfile`
- **Local Demo Persistence:** SQLite3 + local filesystem bucket
- **Infrastructure as Code:** AWS CloudFormation (YAML)
- **Testing & Logging:** Pytest (`unittest.mock`) + Python `logging` (`RotatingFileHandler`)

---

## Project Structure

```text
CloudVault/
├── app.py                              # Main Streamlit entrypoint & workspace launchpad
├── requirements.txt                    # Application dependencies
├── .env.example                        # Safe environment variable template
├── .gitignore                          # Excludes .env, local_data/, logs/, venv/
├── .streamlit/
│   └── config.toml                     # Dark SaaS theme & upload limits
├── pages/
│   ├── 1_Dashboard.py                  # Executive KPIs, charts, recent uploads & activity feed
│   ├── 2_My_Files.py                   # Search, filter, sort, preview, metadata edit, download, delete
│   ├── 3_Upload_Files.py               # Multi-file upload, validation, progress bars, Lambda trigger
│   ├── 4_File_Processing.py            # Processing status, extracted JSON inspector & API console
│   ├── 5_Shared_Files.py               # Temporary presigned URL generator, audit & revocation
│   ├── 6_Analytics.py                  # Interactive Plotly analytics & CSV export
│   ├── 7_Settings.py                   # Mode switcher, AWS config, health check, demo tools & logs
│   └── 8_About_Project.py              # Architecture diagram, AWS service roles & security guide
├── modules/
│   ├── config.py                       # AppConfig, allowed extensions & Boto3 session builder
│   ├── logger.py                       # Rotating file + memory ring-buffer logger
│   ├── models.py                       # Dataclasses (FileRecord, ActivityLog, ShareLink, etc.)
│   ├── local_storage.py                # SQLite + local disk engine & sample dataset seeder
│   ├── file_processor.py               # Validation, magic-byte checks & metadata extraction
│   ├── s3_service.py                   # Dual-mode S3 upload, download, delete & presigned URLs
│   ├── dynamodb_service.py             # Dual-mode DynamoDB CRUD, Decimal helpers, logs & shares
│   ├── lambda_service.py               # Dual-mode Lambda invocation & local trigger simulator
│   ├── api_service.py                  # Dual-mode API Gateway REST client & simulator
│   ├── analytics.py                    # KPI aggregation & Plotly figure builders
│   ├── service_factory.py              # High-level workflows & STS/AWS health diagnostics
│   └── ui_components.py                # Branded sidebar, mode banners, KPI cards & badges
├── lambda_functions/
│   └── file_processor/
│       ├── lambda_function.py          # AWS Lambda handler (S3 Events + API Gateway + Direct Invoke)
│       └── requirements.txt            # Lambda layer dependencies
├── infrastructure/
│   ├── cloudformation.yaml             # Complete AWS CloudFormation IaC template
│   └── deploy.sh                       # Manual CLI deployment script for stack + Lambda zip
├── tests/
│   ├── conftest.py                     # Shared fixtures & generated binary payloads
│   ├── test_file_processor.py          # Validation & extraction tests (all 7 formats)
│   ├── test_s3_service.py              # Local & mocked AWS S3 service tests
│   ├── test_dynamodb_service.py        # Local SQLite & mocked AWS DynamoDB tests
│   ├── test_lambda_and_api.py          # End-to-end, Lambda handler & CloudFormation YAML tests
│   └── test_analytics.py               # KPI & Plotly chart generation tests
└── assets/
    ├── styles.css                      # Enterprise SaaS stylesheet
    └── architecture.svg                # High-resolution AWS architecture diagram
```

---

## Installation & Local Demo Mode Setup

You can run CloudVault locally in under 2 minutes with **no AWS account required**:

```bash
# 1. Clone or open the repository
cd CloudVault

# 2. (Recommended) Create and activate a virtual environment
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# macOS / Linux:
# source .venv/bin/activate

# 3. Install dependencies
pip install -r requirements.txt

# 4. Copy the environment template (defaults to APP_MODE=local)
copy .env.example .env    # Windows
# cp .env.example .env    # macOS / Linux

# 5. Launch CloudVault
streamlit run app.py
```

Open `http://localhost:8501` in your browser. Click **"Load Sample Portfolio Dataset (6 Files)"** on the home screen (or upload your own files) to explore all 8 pages immediately!

---

## AWS Cloud Mode Setup & Deployment Instructions

> **Important Cost & Approval Notice:** Deploying CloudFormation resources provisions live AWS infrastructure in your account. Review the Free Tier notes below before executing deployment commands.

### Step 1: Configure AWS CLI Credentials (Never Hardcode Keys)
Install AWS CLI v2 and configure a named profile or default credentials:
```bash
aws configure
# Enter your IAM user's Access Key ID, Secret Access Key, and Region (e.g., us-east-1)
```

### Step 2: Validate & Deploy CloudFormation Stack
Review `infrastructure/cloudformation.yaml`, then run:
```bash
aws cloudformation validate-template \
  --template-body file://infrastructure/cloudformation.yaml

aws cloudformation deploy \
  --template-file infrastructure/cloudformation.yaml \
  --stack-name cloudvault-dev \
  --parameter-overrides Environment=dev DynamoDBBillingMode=PROVISIONED \
  --capabilities CAPABILITY_NAMED_IAM \
  --region us-east-1
```

### Step 3: Package & Deploy AWS Lambda Function Code
Use the included `infrastructure/deploy.sh` script (macOS/Linux/Git Bash) or package manually:
```bash
chmod +x infrastructure/deploy.sh
./infrastructure/deploy.sh dev us-east-1
```

### Step 4: Configure `.env` for AWS Cloud Mode
Copy the values printed under **CloudFormation Outputs** into `.env`:
```env
APP_MODE=aws
AWS_REGION=us-east-1
AWS_PROFILE=default
S3_BUCKET_NAME=cloudvault-storage-dev-<account-id>-us-east-1
DYNAMODB_TABLE_NAME=cloudvault-files-dev
DYNAMODB_ACTIVITIES_TABLE=cloudvault-activities-dev
DYNAMODB_SHARES_TABLE=cloudvault-shares-dev
LAMBDA_FUNCTION_NAME=cloudvault-file-processor-dev
API_GATEWAY_URL=https://<api-id>.execute-api.us-east-1.amazonaws.com/dev
API_GATEWAY_API_KEY=<your-api-key-from-apigateway-console>
```

Attach the output `StreamlitClientPolicyArn` managed policy to your IAM user/role for least-privilege access, restart Streamlit, and run **Settings -> Service Health Check** to verify all 5 AWS services.

### Step 5: Teardown (Avoid Ongoing Charges)
Empty the S3 bucket first, then delete the CloudFormation stack:
```bash
aws s3 rm s3://<S3_BUCKET_NAME> --recursive
aws cloudformation delete-stack --stack-name cloudvault-dev --region us-east-1
```

### AWS Free Tier & Potential Charges
- **Always Free:** DynamoDB (25 GB storage + 25 RCU / 25 WCU total — our template provisions 5 RCU / 5 WCU per table + GSI = 20 RCU / 20 WCU total!), AWS Lambda (1M requests + 400,000 GB-sec/month).
- **12-Month Free Tier:** Amazon S3 (5 GB Standard storage, 20,000 GET, 2,000 PUT), Amazon API Gateway (1M REST calls/month), CloudWatch Logs (5 GB ingestion/storage; 14-day retention configured).
- **May Incur Charges:** Exceeding Free Tier quotas, using S3/API Gateway after the 12-month Free Tier window expires, switching DynamoDB to `PAY_PER_REQUEST`, or transferring large files across regions/internet egress.

---

## Security Considerations

1. **Zero Hardcoded Secrets:** AWS keys are never written to source code or UI settings. Boto3 uses the standard AWS credential provider chain (`AWS_PROFILE`, environment variables, or IAM Instance/Task Roles).
2. **Private-by-Default S3 Bucket:** All four S3 `PublicAccessBlockConfiguration` settings are enforced, plus a Bucket Policy denying any non-TLS (`aws:SecureTransport: false`) requests.
3. **Encryption at Rest:** Every uploaded object specifies `ServerSideEncryption=AES256`, and all DynamoDB tables enable SSE.
4. **Scoped Temporary Access:** File downloads and shares use short-lived S3 presigned URLs instead of public ACLs.
5. **Confused Deputy Prevention:** `S3InvokeLambdaPermission` explicitly locks both `SourceAccount` and `SourceArn`.
6. **Input Validation:** Filenames are sanitized against path traversal (`../`), file extensions are strictly allowlisted, sizes are bounded, and binary magic bytes are verified.

---

## Running Unit Tests

All unit tests run offline using `pytest` and mocked AWS Boto3 clients:

```bash
pytest -v
```

---

## Screenshots

> After launching `streamlit run app.py` and loading the sample dataset, capture screenshots of these key views for your portfolio/GitHub showcase:
> - **Dashboard:** KPI cards, file type donut, category storage chart, and live activity feed.
> - **Upload Files:** Pre-upload validation table and live progress bar.
> - **File Processing:** Extracted metadata JSON (PDF pages, image dimensions, CSV columns) + API Gateway console.
> - **Storage Analytics:** Interactive Plotly timeline, quota gauge, and size distribution charts.

---

## Known Limitations & Future Enhancements

### Current Limitations
- **Authentication:** Designed as a single-tenant workspace; multi-user authentication (e.g., AWS Cognito) is not enabled by default.
- **Native Presigned URL Revocation:** In AWS S3, once a presigned URL is issued, marking it revoked in DynamoDB updates CloudVault's audit table, though S3 itself honors the cryptographic signature until its TTL expires (use short TTLs for sensitive documents).
- **Large File Streaming:** Streamlit uploads files through server memory; for multi-gigabyte files, direct browser-to-S3 presigned POST uploads are recommended.

### Planned Future Enhancements
- **Amazon Cognito Authentication** with per-user S3 key prefixes (`users/{sub}/uploads/`) and IAM session policies.
- **Amazon CloudFront** signed URLs for low-latency global downloads.
- **Amazon Textract / Rekognition** integration in Lambda for OCR text indexing and automated image tagging.
- **S3 Object Versioning & Glacier Lifecycle Policies** for enterprise archival compliance.
