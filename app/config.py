"""Centralized configuration and credit/stability guardrails for DataSathi."""

from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Core GCP settings (set via .env locally or Cloud Run env vars)
    gcp_project_id: str = ""
    gcp_region: str = "us-central1"
    gcs_bucket: str = ""
    bq_dataset: str = "datasathi"
    pubsub_topic: str = "datasathi-pipeline-alerts"
    pipeline_id: str = "orders_daily_pipeline"

    # Vertex AI Gemini models
    live_model_id: str = "gemini-live-2.5-flash-native-audio"
    live_location: str = "us-central1"
    text_model_id: str = "gemini-3-flash-preview"
    text_location: str = "global"

    # Google Cloud Model Armor (Layer-1 AI Firewall)
    model_armor_enabled: bool = False
    model_armor_location: str = "us-central1"
    model_armor_template_id: str = ""
    model_armor_fail_open: bool = True

    # Vertex AI Agent Engine (Managed Sessions + Memory Bank)
    agent_engine_enabled: bool = False
    agent_engine_location: str = "us-central1"
    agent_engine_id: str = ""

    # Phase 1 adapter mode
    use_real_pipeline: bool = False
    default_run_date: str = "2026-12-05"

    # Credit & rate-limit safeguards ($100 budget protection)
    voice_session_max_seconds: int = 240
    voice_session_warn_seconds: int = 210
    max_concurrent_voice_sessions: int = 4
    demo_action_cooldown_seconds: int = 8

    # Public app URL for Slack "Brief me" deep links
    app_base_url: str = "http://localhost:8080"

    # External integrations (optional until configured)
    slack_bot_token: str = ""
    slack_channel_id: str = ""
    github_token: str = ""
    github_repo: str = ""


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
