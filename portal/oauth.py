"""OAuth 2.0 login helpers for Google and GitHub (env-configured only)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Mapping
from urllib.parse import urlencode

import httpx

SUPPORTED_PROVIDERS = ("google", "github")


class OAuthError(RuntimeError):
    """Raised when OAuth configuration, token exchange, or profile fetch fails."""


@dataclass(frozen=True)
class OAuthProviderSpec:
    name: str
    client_id_env: tuple[str, ...]
    client_secret_env: tuple[str, ...]
    auth_url: str
    token_url: str
    userinfo_url: str
    scopes: str
    emails_url: str = ""


_PROVIDER_SPECS: dict[str, OAuthProviderSpec] = {
    "google": OAuthProviderSpec(
        name="google",
        client_id_env=("JOBSEARCH_GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_ID"),
        client_secret_env=("JOBSEARCH_GOOGLE_CLIENT_SECRET", "GOOGLE_CLIENT_SECRET"),
        auth_url="https://accounts.google.com/o/oauth2/v2/auth",
        token_url="https://oauth2.googleapis.com/token",
        userinfo_url="https://openidconnect.googleapis.com/v1/userinfo",
        scopes="openid email profile",
    ),
    "github": OAuthProviderSpec(
        name="github",
        client_id_env=("JOBSEARCH_GITHUB_CLIENT_ID", "GITHUB_CLIENT_ID"),
        client_secret_env=("JOBSEARCH_GITHUB_CLIENT_SECRET", "GITHUB_CLIENT_SECRET"),
        auth_url="https://github.com/login/oauth/authorize",
        token_url="https://github.com/login/oauth/access_token",
        userinfo_url="https://api.github.com/user",
        scopes="read:user user:email",
        emails_url="https://api.github.com/user/emails",
    ),
}


@dataclass(frozen=True)
class OAuthConfig:
    provider: str
    client_id: str
    client_secret: str
    spec: OAuthProviderSpec


@dataclass(frozen=True)
class OAuthProfile:
    provider: str
    provider_user_id: str
    email: str
    name: str


def _first_env(names: tuple[str, ...], env: Mapping[str, str]) -> str:
    for name in names:
        val = str(env.get(name, "")).strip()
        if val:
            return val
    return ""


def get_provider_config(
    provider: str, env: Mapping[str, str] | None = None
) -> OAuthConfig | None:
    """Return OAuthConfig when both client ID and secret env vars are set."""
    spec = _PROVIDER_SPECS.get(provider)
    if spec is None:
        return None
    source = env if env is not None else os.environ
    client_id = _first_env(spec.client_id_env, source)
    client_secret = _first_env(spec.client_secret_env, source)
    if not client_id or not client_secret:
        return None
    return OAuthConfig(
        provider=provider,
        client_id=client_id,
        client_secret=client_secret,
        spec=spec,
    )


def enabled_providers(env: Mapping[str, str] | None = None) -> dict[str, bool]:
    """Return mapping of supported OAuth providers to whether they are configured."""
    return {
        name: get_provider_config(name, env=env) is not None
        for name in SUPPORTED_PROVIDERS
    }


def build_authorization_url(
    config: OAuthConfig, *, redirect_uri: str, state: str
) -> str:
    """Build the provider OAuth authorization redirect URL with CSRF state."""
    params: dict[str, str] = {
        "client_id": config.client_id,
        "redirect_uri": redirect_uri,
        "scope": config.spec.scopes,
        "state": state,
    }
    if config.provider == "google":
        params["response_type"] = "code"
        params["access_type"] = "online"
        params["prompt"] = "select_account"
    return f"{config.spec.auth_url}?{urlencode(params)}"


def _parse_google_profile(data: Any) -> OAuthProfile:
    if not isinstance(data, dict):
        raise OAuthError("Respons profil Google tidak valid.")
    sub = str(data.get("sub") or "").strip()
    email = str(data.get("email") or "").strip()
    verified = data.get("email_verified")
    if verified is False or (isinstance(verified, str) and verified.lower() == "false"):
        raise OAuthError("Email Google Anda belum terverifikasi.")
    if not sub or not email:
        raise OAuthError("Data akun Google tidak lengkap.")
    name = str(data.get("name") or "").strip()
    return OAuthProfile(provider="google", provider_user_id=sub, email=email, name=name)


def _pick_github_verified_email(emails_data: Any) -> str:
    if not isinstance(emails_data, list):
        return ""
    fallback = ""
    for item in emails_data:
        if not isinstance(item, dict):
            continue
        addr = str(item.get("email") or "").strip()
        if not addr or not item.get("verified"):
            continue
        if item.get("primary"):
            return addr
        if not fallback:
            fallback = addr
    return fallback


def _parse_github_profile(
    user_data: Any,
    *,
    client: httpx.Client,
    headers: dict[str, str],
    emails_url: str,
) -> OAuthProfile:
    if not isinstance(user_data, dict):
        raise OAuthError("Respons profil GitHub tidak valid.")
    uid = str(user_data.get("id") or "").strip()
    if not uid:
        raise OAuthError("ID pengguna GitHub tidak ditemukan.")
    email = str(user_data.get("email") or "").strip()
    if not email and emails_url:
        resp = client.get(emails_url, headers=headers)
        if resp.status_code >= 400:
            raise OAuthError("Gagal mengambil email terverifikasi dari GitHub.")
        email = _pick_github_verified_email(resp.json())
    if not email:
        raise OAuthError("Akun GitHub tidak memiliki email terverifikasi.")
    name = str(user_data.get("name") or user_data.get("login") or "").strip()
    return OAuthProfile(provider="github", provider_user_id=uid, email=email, name=name)


def exchange_code_for_profile(
    config: OAuthConfig,
    *,
    code: str,
    redirect_uri: str,
    http_client: httpx.Client | None = None,
) -> OAuthProfile:
    """Exchange OAuth authorization code for an access token and normalized user profile."""
    if not code.strip():
        raise OAuthError("Kode otorisasi OAuth kosong.")

    def _run(client: httpx.Client) -> OAuthProfile:
        token_payload = {
            "client_id": config.client_id,
            "client_secret": config.client_secret,
            "code": code,
            "redirect_uri": redirect_uri,
        }
        if config.provider == "google":
            token_payload["grant_type"] = "authorization_code"

        token_resp = client.post(
            config.spec.token_url,
            data=token_payload,
            headers={"Accept": "application/json"},
        )
        if token_resp.status_code >= 400:
            raise OAuthError("Gagal menukar kode otorisasi dengan token.")
        token_data = token_resp.json()
        access_token = (
            str(token_data.get("access_token") or "").strip()
            if isinstance(token_data, dict)
            else ""
        )
        if not access_token:
            raise OAuthError("Token akses OAuth tidak diterima.")

        auth_headers = {
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/json",
        }
        if config.provider == "github":
            auth_headers["Accept"] = "application/vnd.github+json"

        profile_resp = client.get(config.spec.userinfo_url, headers=auth_headers)
        if profile_resp.status_code >= 400:
            raise OAuthError("Gagal mengambil profil pengguna dari penyedia.")
        profile_data = profile_resp.json()

        if config.provider == "google":
            return _parse_google_profile(profile_data)
        return _parse_github_profile(
            profile_data,
            client=client,
            headers=auth_headers,
            emails_url=config.spec.emails_url,
        )

    try:
        if http_client is not None:
            return _run(http_client)
        with httpx.Client(timeout=10.0) as client:
            return _run(client)
    except OAuthError:
        raise
    except (httpx.HTTPError, ValueError) as exc:
        raise OAuthError("Koneksi ke penyedia OAuth gagal.") from exc
