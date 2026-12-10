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


def build_jenkins_onboarding(project: Project, *, public_url: str) -> GitHubOnboardingRead:
    """Jenkins: the pipeline reports through ops/dataops/dataops_client.py (stdlib only)."""
    project_ref = project.project_ref.replace("'", "")
    jenkinsfile = """// Add to the existing declarative pipeline (see ops/dataops/README.md)
environment {
    DATAOPS_URL = credentials('dataops-url')
    DATAOPS_TOKEN = credentials('dataops-token')
    DATAOPS_PROVIDER = 'jenkins'
    DATAOPS_PROJECT_REF = '__PROJECT_REF__'
}
stages {
    stage('DataOps: start') {
        steps { sh 'python3 ops/dataops/dataops_client.py event RUNNING' }
    }
    // ... your stages; set env.DATAOPS_STAGE = '<name>' at the start of each ...
}
post {
    success { sh 'python3 ops/dataops/dataops_client.py event SUCCESS' }
    failure { sh 'python3 ops/dataops/dataops_client.py event FAILED --stage "$DATAOPS_STAGE"' }
}
""".replace("__PROJECT_REF__", project_ref)
    recovery = """Jenkins job: dataops-recovery  (Pipeline from SCM, script path
ops/dataops/Jenkinsfile.dataops-recovery)

Parameters are sent by the platform: RECOVERY_ACTION, INCIDENT_ID, ATTEMPT_ID,
IDEMPOTENCY_KEY, EXTERNAL_REFERENCE, PROJECT_REF, BRANCH, SOURCE_RUN, FAILED_STAGE,
PARAMETERS_JSON. The job runs the action and reports verification back.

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
