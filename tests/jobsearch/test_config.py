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
    "JOBSEARCH_TIMEOUT",
    "JOBSEARCH_SEARCH_PROVIDER",
    "JOBSEARCH_SEARCH_API_KEY_ENV",
    "JOBSEARCH_CV_ENGINE",
    "JOBSEARCH_COVER_ENGINE",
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

    def test_api_key_comes_from_env(self):
        with tempfile.TemporaryDirectory() as tmp, clean_env():
            path = Path(tmp) / "config.toml"
            path.write_text('[llm]\napi_key_env = "MY_TEST_KEY"\n', encoding="utf-8")
            with mock.patch.dict(os.environ, {"MY_TEST_KEY": "secret"}, clear=False):
                cfg = config.load(path)
                self.assertEqual(cfg.api_key(), "secret")


if __name__ == "__main__":
    unittest.main()
