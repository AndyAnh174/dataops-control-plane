import json

from dataops_control_plane.api.schemas import GitHubOnboardingRead, OnboardingSecretRead
from dataops_control_plane.domain.models import Project


def build_github_onboarding(project: Project, *, public_url: str) -> GitHubOnboardingRead:
    branch = json.dumps(project.default_branch)
    workflow = f"""name: DataOps Pipeline

on:
  push:
    branches:
      - {branch}
  workflow_dispatch:

permissions:
  contents: read

jobs:
  dataops:
    runs-on: ubuntu-latest
    steps:
      - name: Check out repository
        uses: actions/checkout@v4
      - name: Run DataOps pipeline
        uses: AndyAnh174/dataops-agent@v0
        env:
          DATAOPS_URL: ${{{{ secrets.DATAOPS_URL }}}}
          DATAOPS_TOKEN: ${{{{ secrets.DATAOPS_TOKEN }}}}
"""
    dataops_config = """version: 1
pipeline:
  stages:
    - name: test
      run: echo \"Replace this command with your test command\"
"""
    return GitHubOnboardingRead(
        provider="github",
        project_id=project.id,
        project_ref=project.project_ref,
        workflow_path=".github/workflows/dataops.yml",
        workflow_yaml=workflow,
        dataops_config_path="dataops.yaml",
        dataops_config_yaml=dataops_config,
        required_secrets=[
            OnboardingSecretRead(
                name="DATAOPS_URL",
                value=public_url.rstrip("/"),
                sensitive=False,
                description="Public URL of this DataOps Platform",
            ),
            OnboardingSecretRead(
                name="DATAOPS_TOKEN",
                value=None,
                sensitive=True,
                description="Project token shown once when it is created",
            ),
        ],
    )


CLI_PATH = "ops/dataops/dataops-cli.py"


def _cli_download(public_url: str) -> str:
    return f"curl -fsSL {public_url.rstrip('/')}/agent/dataops-cli.py -o {CLI_PATH}"


def build_jenkins_onboarding(project: Project, *, public_url: str) -> GitHubOnboardingRead:
    """Jenkins: the pipeline reports through dataops-cli (one stdlib-only file, Python 3.9+)."""
    project_ref = project.project_ref.replace("'", "")
    jenkinsfile = """// Get the client once and commit it (docs/17-install-and-integrate.md):
//   __DOWNLOAD__
environment {
    DATAOPS_URL = credentials('dataops-url')
    DATAOPS_TOKEN = credentials('dataops-token')
    DATAOPS_PROVIDER = 'jenkins'
    DATAOPS_PROJECT_REF = '__PROJECT_REF__'
}
stages {
    stage('DataOps: start') {
        steps { sh 'python3 __CLI__ event RUNNING' }
    }
    stage('Data tests') {  // optional: one JSON config per batch type
        steps {
            sh 'python3 __CLI__ profile "$BATCH_CSV" --config ops/dataops/batch.json --out dq.json'
            sh 'python3 __CLI__ report dq.json --gate'  // exit 3: batch held
        }
    }
    // ... your stages; set env.DATAOPS_STAGE = '<name>' at the start of each ...
}
post {
    success { sh 'python3 __CLI__ event SUCCESS' }
    failure { sh 'python3 __CLI__ event FAILED --stage "$DATAOPS_STAGE"' }
}
"""
    jenkinsfile = (
        jenkinsfile.replace("__DOWNLOAD__", _cli_download(public_url))
        .replace("__CLI__", CLI_PATH)
        .replace("__PROJECT_REF__", project_ref)
    )
    recovery = f"""Jenkins job: dataops-recovery  (Pipeline from SCM)

Parameters are sent by the platform: RECOVERY_ACTION, INCIDENT_ID, ATTEMPT_ID,
IDEMPOTENCY_KEY, EXTERNAL_REFERENCE, PROJECT_REF, BRANCH, SOURCE_RUN, FAILED_STAGE,
PARAMETERS_JSON. The job runs the action, re-tests, and reports the result:
  python3 {CLI_PATH} verify --status PASSED   (or FAILED)

Platform settings:
  DATAOPS_JENKINS_URL=https://jenkins.example.com
  DATAOPS_JENKINS_USER=dataops-recovery
  DATAOPS_JENKINS_API_TOKEN=<API token of that user>
"""
    return GitHubOnboardingRead(
        provider="jenkins",
        project_id=project.id,
        project_ref=project.project_ref,
        workflow_path="Jenkinsfile",
        workflow_yaml=jenkinsfile,
        dataops_config_path="Jenkins job: dataops-recovery",
        dataops_config_yaml=recovery,
        required_secrets=[
            OnboardingSecretRead(
                name="dataops-url",
                value=public_url.rstrip("/"),
                sensitive=False,
                description="Jenkins credential (secret text): URL of this DataOps Platform",
            ),
            OnboardingSecretRead(
                name="dataops-token",
                value=None,
                sensitive=True,
                description="Jenkins credential (secret text): project token shown once",
            ),
        ],
    )


def build_gitlab_onboarding(project: Project, *, public_url: str) -> GitHubOnboardingRead:
    """GitLab CI: dataops-cli in a job; recovery through the signed webhook executor."""
    gitlab_ci = f"""# Get the client once and commit it (docs/17-install-and-integrate.md):
#   {_cli_download(public_url)}
data-tests:
  image: python:3.12-slim
  variables:
    DATAOPS_PROVIDER: gitlab
    DATAOPS_PROJECT_REF: $CI_PROJECT_PATH
  script:
    - python3 {CLI_PATH} event RUNNING
    - python3 {CLI_PATH} profile data/batch.csv --config ops/dataops/batch.json --out dq.json
    - python3 {CLI_PATH} report dq.json --gate
  after_script:
    - STATUS=$([ "$CI_JOB_STATUS" = success ] && echo SUCCESS || echo FAILED)
    - python3 {CLI_PATH} event "$STATUS" --stage data-tests
"""
    recovery = f"""Recovery reaches GitLab through a signed webhook. Platform settings:
  DATAOPS_RECOVERY_WEBHOOK_URL=https://ci.example.com/hooks/dataops
  DATAOPS_RECOVERY_WEBHOOK_SECRET=<16+ random characters, shared with the receiver>

The receiver checks
  X-DataOps-Signature == "sha256=" + HMAC_SHA256(secret, X-DataOps-Timestamp + "." + body)
rejects timestamps older than 5 minutes, then starts the recovery pipeline (pipeline
trigger token) with recovery_action, incident_id, attempt_id, idempotency_key and
external_reference from the JSON body. The pipeline re-tests and reports:
  python3 {CLI_PATH} verify --status PASSED   (or FAILED)
with INCIDENT_ID, ATTEMPT_ID, IDEMPOTENCY_KEY, EXTERNAL_REFERENCE in the environment.
"""
    return GitHubOnboardingRead(
        provider="gitlab",
        project_id=project.id,
        project_ref=project.project_ref,
        workflow_path=".gitlab-ci.yml",
        workflow_yaml=gitlab_ci,
        dataops_config_path="Recovery webhook",
        dataops_config_yaml=recovery,
        required_secrets=[
            OnboardingSecretRead(
                name="DATAOPS_URL",
                value=public_url.rstrip("/"),
                sensitive=False,
                description="GitLab CI/CD variable: URL of this DataOps Platform",
            ),
            OnboardingSecretRead(
                name="DATAOPS_TOKEN",
                value=None,
                sensitive=True,
                description="GitLab CI/CD variable (masked, protected): project token shown once",
            ),
        ],
    )
