import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from jobsearch import config
from jobsearch.errors import ConfigError

ENV_KEYS = [
    "JOBSEARCH_CONFIG",
    "JOBSEARCH_BASE_URL",
    "JOBSEARCH_MODEL",
    "JOBSEARCH_API_KEY_ENV",
    "JOBSEARCH_TEMPERATURE",
    "JOBSEARCH_MAX_TOKENS",
    "JOBSEARCH_SEND_TEMPERATURE",
    "JOBSEARCH_SEND_MAX_TOKENS",
    "JOBSEARCH_MAX_COMPLETION_TOKENS",
    "JOBSEARCH_TIMEOUT",
    "JOBSEARCH_SEARCH_PROVIDER",
    "JOBSEARCH_SEARCH_API_KEY_ENV",
    "JOBSEARCH_BRAVE_API_KEY_ENV",
    "JOBSEARCH_TAVILY_API_KEY_ENV",
    "JOBSEARCH_SEARCH_FALLBACKS",
    "BRAVE_API_KEY",
    "TAVILY_API_KEY",
    "SEARCH_API_KEY",
    "JOBSEARCH_CV_ENGINE",
    "JOBSEARCH_COVER_ENGINE",
    "JOBSEARCH_SCRAPE_INTERVAL_HOURS",
    "JOBSEARCH_GMAIL_SYNC_ENABLED",
    "JOBSEARCH_GMAIL_SYNC_INTERVAL_HOURS",
    "JOBSEARCH_NOTIFY_EMAIL",
    "JOBSEARCH_NOTIFY_NEW_JOBS",
    "JOBSEARCH_NOTIFY_DRAFT_READY",
    "JOBSEARCH_NOTIFY_SCRAPE_ERROR",
    "JOBSEARCH_NOTIFY_GMAIL_PROPOSALS",
]


def clean_env():
    return mock.patch.dict(os.environ, {key: "" for key in ENV_KEYS}, clear=False)


class ConfigTest(unittest.TestCase):
    def test_defaults_when_file_absent(self):
        with tempfile.TemporaryDirectory() as tmp, clean_env():
            path = Path(tmp) / "config.toml"
            cfg = config.load(path)
            self.assertEqual(cfg.path, path)
            self.assertEqual(cfg.llm.model, "gpt-4o-mini")
            self.assertEqual(cfg.llm.base_url, "https://api.openai.com/v1")
            self.assertEqual(cfg.llm.temperature, 0.2)
            self.assertEqual(cfg.llm.max_tokens, 8192)
            self.assertTrue(cfg.llm.send_temperature)
            self.assertTrue(cfg.llm.send_max_tokens)
            self.assertIsNone(cfg.llm.max_completion_tokens)
            self.assertEqual(cfg.search.provider, "duckduckgo")
            self.assertEqual(cfg.tex.cv_engine, "lualatex")

    def test_file_values_are_loaded(self):
        with tempfile.TemporaryDirectory() as tmp, clean_env():
            path = Path(tmp) / "config.toml"
            path.write_text(
                '[llm]\n'
                'base_url = "https://openrouter.ai/api/v1"\n'
                'model = "deepseek/deepseek-chat"\n'
                'temperature = 0.5\n'
                '[search]\n'
                'provider = "brave"\n',
                encoding="utf-8",
            )
            cfg = config.load(path)
            self.assertEqual(cfg.llm.base_url, "https://openrouter.ai/api/v1")
            self.assertEqual(cfg.llm.model, "deepseek/deepseek-chat")
            self.assertEqual(cfg.llm.temperature, 0.5)
            self.assertEqual(cfg.search.provider, "brave")

    def test_env_overrides_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            overrides = {
                "JOBSEARCH_CONFIG": "",
                "JOBSEARCH_MODEL": "env-model",
                "JOBSEARCH_TEMPERATURE": "0.7",
                "JOBSEARCH_MAX_TOKENS": "1024",
            }
            with mock.patch.dict(os.environ, overrides, clear=False):
                cfg = config.load(path)
            self.assertEqual(cfg.llm.model, "env-model")
            self.assertEqual(cfg.llm.temperature, 0.7)
            self.assertEqual(cfg.llm.max_tokens, 1024)

    def test_payload_flags_and_max_completion_tokens(self):
        with tempfile.TemporaryDirectory() as tmp, clean_env():
            path = Path(tmp) / "config.toml"
            path.write_text(
                "[llm]\n"
                "send_temperature = false\n"
                "send_max_tokens = false\n"
                "max_completion_tokens = 4096\n",
                encoding="utf-8",
            )
            cfg = config.load(path)
            self.assertFalse(cfg.llm.send_temperature)
            self.assertFalse(cfg.llm.send_max_tokens)
            self.assertEqual(cfg.llm.max_completion_tokens, 4096)

    def test_payload_flags_must_be_boolean(self):
        for body in (
            "[llm]\nsend_temperature = 1\n",
            '[llm]\nsend_max_tokens = "true"\n',
        ):
            with self.subTest(body=body), tempfile.TemporaryDirectory() as tmp, clean_env():
                path = Path(tmp) / "config.toml"
                path.write_text(body, encoding="utf-8")
                with self.assertRaises(ConfigError):
                    config.load(path)

    def test_max_completion_tokens_must_be_positive_integer(self):
        for value in ("0", "-1", "1.5", "true"):
            with self.subTest(value=value), tempfile.TemporaryDirectory() as tmp, clean_env():
                path = Path(tmp) / "config.toml"
                path.write_text(
                    f"[llm]\nmax_completion_tokens = {value}\n", encoding="utf-8"
                )
                with self.assertRaises(ConfigError):
                    config.load(path)

    def test_payload_flag_env_overrides(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            overrides = {
                "JOBSEARCH_CONFIG": "",
                "JOBSEARCH_SEND_TEMPERATURE": "false",
                "JOBSEARCH_SEND_MAX_TOKENS": "false",
                "JOBSEARCH_MAX_COMPLETION_TOKENS": "2048",
            }
            with mock.patch.dict(os.environ, overrides, clear=False):
                cfg = config.load(path)
            self.assertFalse(cfg.llm.send_temperature)
            self.assertFalse(cfg.llm.send_max_tokens)
            self.assertEqual(cfg.llm.max_completion_tokens, 2048)

    def test_dump_roundtrip_preserves_payload_flags(self):
        with tempfile.TemporaryDirectory() as tmp, clean_env():
            path = Path(tmp) / "config.toml"
            cfg = config.Config(
                path=path,
                llm=config.LLMConfig(
                    send_temperature=False,
                    send_max_tokens=False,
                    max_completion_tokens=4096,
                ),
            )
            config.save(cfg)
            loaded = config.load(path)
            self.assertFalse(loaded.llm.send_temperature)
            self.assertFalse(loaded.llm.send_max_tokens)
            self.assertEqual(loaded.llm.max_completion_tokens, 4096)

    def test_search_fallback_defaults_and_validation(self):
        with tempfile.TemporaryDirectory() as tmp, clean_env():
            cfg = config.load(Path(tmp) / "config.toml")
            self.assertEqual(
                cfg.search.fallback_providers, ["brave", "tavily", "duckduckgo"]
            )
            self.assertEqual(cfg.search.brave_api_key_env, "BRAVE_API_KEY")
            self.assertEqual(cfg.search.tavily_api_key_env, "TAVILY_API_KEY")

        with tempfile.TemporaryDirectory() as tmp, clean_env():
            path = Path(tmp) / "config.toml"
            path.write_text(
                '[search]\nfallback_providers = ["brave", "serper"]\n',
                encoding="utf-8",
            )
            with self.assertRaises(ConfigError):
                config.load(path)

    def test_search_key_precedence(self):
        with tempfile.TemporaryDirectory() as tmp, clean_env():
            path = Path(tmp) / "config.toml"
            path.write_text('[search]\nprovider = "brave"\n', encoding="utf-8")
            with mock.patch.dict(
                os.environ,
                {"BRAVE_API_KEY": "specific", "SEARCH_API_KEY": "generic"},
                clear=False,
            ):
                cfg = config.load(path)
                self.assertEqual(cfg.search_api_key("brave"), "specific")

        with tempfile.TemporaryDirectory() as tmp, clean_env():
            path = Path(tmp) / "config.toml"
            path.write_text('[search]\nprovider = "brave"\n', encoding="utf-8")
            with mock.patch.dict(
                os.environ, {"SEARCH_API_KEY": "generic"}, clear=False
            ):
                cfg = config.load(path)
                self.assertEqual(cfg.search_api_key("brave"), "generic")

        with tempfile.TemporaryDirectory() as tmp, clean_env():
            path = Path(tmp) / "config.toml"
            path.write_text('[search]\nprovider = "duckduckgo"\n', encoding="utf-8")
            with mock.patch.dict(
                os.environ, {"SEARCH_API_KEY": "generic"}, clear=False
            ):
                cfg = config.load(path)
                self.assertEqual(cfg.search_api_key("brave"), "")

    def test_search_fallback_env_override_and_dump(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            with mock.patch.dict(
                os.environ,
                {
                    "JOBSEARCH_SEARCH_FALLBACKS": "tavily,duckduckgo",
                    "JOBSEARCH_BRAVE_API_KEY_ENV": "MY_BRAVE",
                    "JOBSEARCH_TAVILY_API_KEY_ENV": "MY_TAVILY",
                },
                clear=False,
            ):
                cfg = config.load(path)
            self.assertEqual(cfg.search.fallback_providers, ["tavily", "duckduckgo"])
            self.assertEqual(cfg.search.brave_api_key_env, "MY_BRAVE")
            self.assertEqual(cfg.search.tavily_api_key_env, "MY_TAVILY")

        with tempfile.TemporaryDirectory() as tmp, clean_env():
            path = Path(tmp) / "config.toml"
            cfg = config.Config(
                path=path,
                search=config.SearchConfig(
                    provider="tavily",
                    fallback_providers=["brave", "duckduckgo"],
                ),
            )
            config.save(cfg)
            loaded = config.load(path)
            self.assertEqual(loaded.search.provider, "tavily")
            self.assertEqual(loaded.search.fallback_providers, ["brave", "duckduckgo"])

    def test_save_and_load_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp, clean_env():
            path = Path(tmp) / "nested" / "config.toml"
            cfg = config.Config(
                path=path,
                llm=config.LLMConfig(base_url="https://example.test/v1", model="m"),
                search=config.SearchConfig(provider="tavily"),
            )
            config.save(cfg)
            self.assertTrue(path.exists())
            loaded = config.load(path)
            self.assertEqual(loaded.llm.base_url, "https://example.test/v1")
            self.assertEqual(loaded.llm.model, "m")
            self.assertEqual(loaded.search.provider, "tavily")

    def test_invalid_toml_raises(self):
        with tempfile.TemporaryDirectory() as tmp, clean_env():
            path = Path(tmp) / "config.toml"
            path.write_text("[llm\nbad", encoding="utf-8")
            with self.assertRaises(ConfigError):
                config.load(path)

    def test_unknown_field_raises(self):
        with tempfile.TemporaryDirectory() as tmp, clean_env():
            path = Path(tmp) / "config.toml"
            path.write_text("[llm]\nfoo = 1\n", encoding="utf-8")
            with self.assertRaises(ConfigError):
                config.load(path)

    def test_invalid_base_url_raises(self):
        with tempfile.TemporaryDirectory() as tmp, clean_env():
            path = Path(tmp) / "config.toml"
            path.write_text('[llm]\nbase_url = "ftp://nope"\n', encoding="utf-8")
            with self.assertRaises(ConfigError):
                config.load(path)

    def test_scoring_defaults_match_rubric(self):
        with tempfile.TemporaryDirectory() as tmp, clean_env():
            cfg = config.load(Path(tmp) / "config.toml")
            self.assertEqual(
                cfg.scoring.as_dict(),
                {"technical": 30.0, "experience": 25.0, "behavioral": 15.0, "career": 30.0},
            )

    def test_scoring_weights_are_configurable(self):
        with tempfile.TemporaryDirectory() as tmp, clean_env():
            path = Path(tmp) / "config.toml"
            path.write_text(
                "[scoring]\n"
                "technical = 10\n"
                "experience = 20\n"
                "behavioral = 30\n"
                "career = 40\n",
                encoding="utf-8",
            )
            cfg = config.load(path)
            self.assertEqual(
                cfg.scoring.as_dict(),
                {"technical": 10.0, "experience": 20.0, "behavioral": 30.0, "career": 40.0},
            )

    def test_invalid_scoring_weights_raise(self):
        with tempfile.TemporaryDirectory() as tmp, clean_env():
            path = Path(tmp) / "config.toml"
            path.write_text(
                "[scoring]\ntechnical = 0\nexperience = 0\nbehavioral = 0\ncareer = 0\n",
                encoding="utf-8",
            )
            with self.assertRaises(ConfigError):
                config.load(path)

    def test_api_key_comes_from_env(self):
        with tempfile.TemporaryDirectory() as tmp, clean_env():
            path = Path(tmp) / "config.toml"
            path.write_text('[llm]\napi_key_env = "MY_TEST_KEY"\n', encoding="utf-8")
            with mock.patch.dict(os.environ, {"MY_TEST_KEY": "secret"}, clear=False):
                cfg = config.load(path)
                self.assertEqual(cfg.api_key(), "secret")

    def test_schedule_interval_defaults_env_and_validation(self):
        with tempfile.TemporaryDirectory() as tmp, clean_env():
            path = Path(tmp) / "config.toml"
            cfg = config.load(path)
            self.assertEqual(cfg.schedule.interval_hours, 3)

            with mock.patch.dict(
                os.environ, {"JOBSEARCH_SCRAPE_INTERVAL_HOURS": "6"}, clear=False
            ):
                cfg = config.load(path)
                self.assertEqual(cfg.schedule.interval_hours, 6)

            cfg.schedule.interval_hours = 12
            config.save(cfg)
            self.assertEqual(config.load(path).schedule.interval_hours, 12)

        for bad in (0, -1, 13, "abc", True):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    config.parse_interval_hours(bad)
        for toml_body in (
            "[schedule]\ninterval_hours = 0\n",
            "[schedule]\ninterval_hours = 13\n",
            "[schedule]\ninterval_hours = true\n",
        ):
            with self.subTest(toml_body=toml_body), tempfile.TemporaryDirectory() as tmp, clean_env():
                path = Path(tmp) / "config.toml"
                path.write_text(toml_body, encoding="utf-8")
                with self.assertRaises(ConfigError):
                    config.load(path)

    def test_notifications_defaults_env_validation_and_persistence(self):
        with tempfile.TemporaryDirectory() as tmp, clean_env():
            path = Path(tmp) / "config.toml"
            cfg = config.load(path)
            self.assertEqual(cfg.notifications.recipient_email, "")
            self.assertFalse(cfg.notifications.notify_new_jobs)
            self.assertFalse(cfg.notifications.notify_draft_ready)
            self.assertFalse(cfg.notifications.notify_scrape_error)
            self.assertFalse(cfg.notifications.notify_gmail_proposals)
            self.assertFalse(cfg.schedule.gmail_sync_enabled)
            self.assertEqual(cfg.schedule.gmail_sync_interval_hours, 6)

            with mock.patch.dict(
                os.environ,
                {
                    "JOBSEARCH_GMAIL_SYNC_ENABLED": "true",
                    "JOBSEARCH_GMAIL_SYNC_INTERVAL_HOURS": "8",
                    "JOBSEARCH_NOTIFY_EMAIL": "me@example.com",
                    "JOBSEARCH_NOTIFY_NEW_JOBS": "true",
                    "JOBSEARCH_NOTIFY_DRAFT_READY": "true",
                    "JOBSEARCH_NOTIFY_SCRAPE_ERROR": "false",
                    "JOBSEARCH_NOTIFY_GMAIL_PROPOSALS": "true",
                },
                clear=False,
            ):
                env_cfg = config.load(path)
                self.assertTrue(env_cfg.schedule.gmail_sync_enabled)
                self.assertEqual(env_cfg.schedule.gmail_sync_interval_hours, 8)
                self.assertEqual(env_cfg.notifications.recipient_email, "me@example.com")
                self.assertTrue(env_cfg.notifications.notify_new_jobs)
                self.assertTrue(env_cfg.notifications.notify_draft_ready)
                self.assertFalse(env_cfg.notifications.notify_scrape_error)
                self.assertTrue(env_cfg.notifications.notify_gmail_proposals)

            cfg.notifications.recipient_email = "owner@example.com"
            cfg.notifications.notify_new_jobs = True
            cfg.notifications.notify_draft_ready = True
            cfg.notifications.notify_scrape_error = True
            config.save(cfg)

            reloaded = config.load(path)
            self.assertEqual(reloaded.notifications.recipient_email, "owner@example.com")
            self.assertTrue(reloaded.notifications.notify_new_jobs)
            self.assertTrue(reloaded.notifications.notify_draft_ready)
            self.assertTrue(reloaded.notifications.notify_scrape_error)

        for bad_toml in (
            '[notifications]\nrecipient_email = "not-an-email"\n',
            '[notifications]\nnotify_new_jobs = "true"\n',
            '[notifications]\nnotify_draft_ready = 1\n',
        ):
            with self.subTest(bad_toml=bad_toml), tempfile.TemporaryDirectory() as tmp, clean_env():
                path = Path(tmp) / "config.toml"
                path.write_text(bad_toml, encoding="utf-8")
                with self.assertRaises(ConfigError):
                    config.load(path)


if __name__ == "__main__":
    unittest.main()
