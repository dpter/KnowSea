"""模型注册表测试：解析优先级、降级、密钥、接口权限与切换生效。"""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

os.environ.setdefault("DATABASE_URL", "sqlite://")
os.environ.setdefault("LOG_FILE_ENABLE", "false")
os.environ.setdefault("LOG_CONSOLE_ENABLE", "false")

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.auth import hash_password
from app.core.config import settings
from app.core.secrets import decrypt, encrypt
from app.db.base import Base, get_db
from app.db.models import (
    ModelInstance, ModelProvider, ModelRoute, User,
)
from app.lm import registry
from app.main import app

PREFIX = "/api/v1"


class SecretTests(TestCase):
    def test_encrypt_roundtrip(self):
        cipher = encrypt("sk-secret-value")
        self.assertTrue(cipher.startswith("v1:"))
        self.assertNotIn("sk-secret-value", cipher)
        self.assertEqual(decrypt(cipher), "sk-secret-value")

    def test_invalid_ciphertext_returns_none(self):
        self.assertIsNone(decrypt("v1:not-base64!!"))
        self.assertIsNone(decrypt("plain-text"))


class RegistryTests(TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        self.engine = create_engine(f"sqlite:///{Path(temp, 'registry.db').as_posix()}")
        self.addCleanup(self.engine.dispose)
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(self.engine, expire_on_commit=False, autoflush=False)
        self.enterContext(patch.object(registry, "SessionLocal", self.sessions))
        self.enterContext(patch.multiple(
            settings, openai_base_url="https://env.example/v1", openai_api_key="env-key",
            default_llm_model="env-model", llm_default_model="env-small",
            query_understanding_model="", context_enrichment_model="",
            llm_timeout=60, llm_max_tokens=1200, llm_default_temperature=0.1))
        registry.invalidate()

    def add_provider(self, **kwargs) -> ModelProvider:
        with self.sessions.begin() as db:
            provider = ModelProvider(id="mp-1", name="测试端点", kind="remote",
                                     base_url="https://remote.example/v1",
                                     api_key_env=kwargs.pop("api_key_env", None),
                                     api_key_cipher=kwargs.pop("api_key_cipher", None),
                                     timeout=30, status=kwargs.pop("status", "active"))
            db.add(provider)
            instance = ModelInstance(id="mi-1", provider_id=provider.id, name="远程实例",
                                     model_id="remote-model", capability="llm",
                                     max_tokens=800, temperature=0.2, status="active")
            db.add(instance)
            return provider

    def route(self, scene="chat", instance_id="mi-1", fallback_id=None):
        with self.sessions.begin() as db:
            db.add(ModelRoute(id=f"r-{scene}", scene=scene, instance_id=instance_id,
                              fallback_instance_id=fallback_id))
        registry.invalidate()

    def test_falls_back_to_settings_when_registry_empty(self):
        resolved = registry.resolve("chat")
        self.assertEqual(resolved.source, "settings")
        self.assertEqual(resolved.model, "env-model")
        self.assertEqual(resolved.api_key, "env-key")

    def test_registry_route_wins_over_settings(self):
        self.add_provider()
        self.route()
        resolved = registry.resolve("chat", use_cache=False)
        self.assertEqual(resolved.source, "registry")
        self.assertEqual(resolved.model, "remote-model")
        self.assertEqual(resolved.max_tokens, 800)

    def test_api_key_from_environment_variable(self):
        self.add_provider(api_key_env="KNOWSEA_TEST_KEY")
        self.route()
        with patch.dict(os.environ, {"KNOWSEA_TEST_KEY": "from-env"}):
            self.assertEqual(registry.resolve("chat", use_cache=False).api_key, "from-env")

    def test_api_key_from_settings_attribute(self):
        # .env 只进 settings，不进 os.environ，也要能取到
        self.add_provider(api_key_env="OPENAI_API_KEY")
        self.route()
        self.assertEqual(registry.resolve("chat", use_cache=False).api_key, "env-key")

    def test_api_key_from_encrypted_column(self):
        self.add_provider(api_key_cipher=encrypt("cipher-key"))
        self.route()
        self.assertEqual(registry.resolve("chat", use_cache=False).api_key, "cipher-key")

    def test_disabled_instance_falls_back_to_settings(self):
        self.add_provider()
        with self.sessions.begin() as db:
            db.get(ModelInstance, "mi-1").status = "disabled"
        self.route()
        resolved = registry.resolve("chat", use_cache=False)
        self.assertEqual(resolved.source, "settings")

    def test_fallback_instance_is_used_when_primary_missing(self):
        self.add_provider()
        with self.sessions.begin() as db:
            db.add(ModelInstance(id="mi-2", provider_id="mp-1", name="降级实例",
                                 model_id="fallback-model", capability="llm", status="active"))
        self.route(instance_id="mi-missing", fallback_id="mi-2")
        resolved = registry.resolve("chat", use_cache=False)
        self.assertEqual(resolved.model, "fallback-model")

    def test_chain_always_contains_settings_safety_net(self):
        self.add_provider()
        self.route()
        chain = registry.resolve_chain("chat")
        self.assertEqual(chain[0].model, "remote-model")
        self.assertEqual(chain[-1].source, "settings")

    def test_invalidate_makes_switch_take_effect_immediately(self):
        self.add_provider()
        self.route()
        self.assertEqual(registry.resolve("chat").model, "remote-model")
        with self.sessions.begin() as db:
            db.get(ModelRoute, "r-chat").instance_id = None
        # 不调 invalidate 时缓存仍然有效
        self.assertEqual(registry.resolve("chat").model, "remote-model")
        registry.invalidate()
        self.assertEqual(registry.resolve("chat").source, "settings")


class ModelsApiTests(TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        self.engine = create_engine(f"sqlite:///{Path(temp, 'models.db').as_posix()}")
        self.addCleanup(self.engine.dispose)
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(self.engine, expire_on_commit=False, autoflush=False)
        with self.sessions.begin() as db:
            db.add_all([
                User(id="usr-admin", username="admin", password_hash=hash_password("admin"),
                     role="admin", kb_ids=[], security_levels=[], is_active=True),
                User(id="usr-op", username="operator", password_hash=hash_password("operator123"),
                     role="user", kb_ids=["kb"], security_levels=["内部"], is_active=True),
            ])
        self.enterContext(patch.object(registry, "SessionLocal", self.sessions))
        self.enterContext(patch.multiple(settings, auth_enabled=True, auth_token_secret="t",
                                         openai_base_url="https://env.example/v1",
                                         openai_api_key="env-key"))

        def database():
            with self.sessions() as db:
                yield db

        self.enterContext(patch.dict(app.dependency_overrides, {get_db: database}))
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def token(self, username="admin", password="admin"):
        return self.client.post(f"{PREFIX}/auth/login",
                                json={"username": username, "password": password}).json()["token"]

    def headers(self, token):
        return {"Authorization": f"Bearer {token}"}

    def test_create_provider_and_instance(self):
        token = self.token()
        provider = self.client.post(f"{PREFIX}/models/providers", headers=self.headers(token), json={
            "name": "百炼", "kind": "remote", "base_url": "https://x.example/v1",
            "api_key_env": "KNOWSEA_LLM_KEY", "timeout": 45,
        }).json()
        self.assertTrue(provider["has_key"])
        self.assertEqual(provider["api_key_env"], "KNOWSEA_LLM_KEY")

        instance = self.client.post(f"{PREFIX}/models/instances", headers=self.headers(token), json={
            "provider_id": provider["id"], "name": "qwen-plus", "model_id": "qwen-plus",
        })
        self.assertEqual(instance.status_code, 201, instance.text)
        self.assertEqual(instance.json()["provider_name"], "百炼")

    def test_secret_never_returned_in_plaintext(self):
        token = self.token()
        provider = self.client.post(f"{PREFIX}/models/providers", headers=self.headers(token), json={
            "name": "带密钥", "kind": "remote", "base_url": "https://x.example/v1",
            "api_key": "sk-super-secret",
        }).json()
        self.assertTrue(provider["has_key"])
        self.assertNotIn("api_key", provider)
        listing = self.client.get(f"{PREFIX}/models/providers", headers=self.headers(token)).text
        self.assertNotIn("sk-super-secret", listing)
        with self.sessions() as db:
            stored = db.get(ModelProvider, provider["id"])
            self.assertNotIn("sk-super-secret", stored.api_key_cipher or "")
            self.assertEqual(decrypt(stored.api_key_cipher), "sk-super-secret")

    def test_route_requires_known_scene(self):
        token = self.token()
        response = self.client.put(f"{PREFIX}/models/routes", headers=self.headers(token),
                                   json={"scene": "not_exist"})
        self.assertEqual(response.status_code, 400)

    def test_route_rejects_same_primary_and_fallback(self):
        token = self.token()
        provider = self.client.post(f"{PREFIX}/models/providers", headers=self.headers(token), json={
            "name": "p", "kind": "remote", "base_url": "https://x.example/v1"}).json()
        instance = self.client.post(f"{PREFIX}/models/instances", headers=self.headers(token), json={
            "provider_id": provider["id"], "name": "i", "model_id": "m"}).json()
        response = self.client.put(f"{PREFIX}/models/routes", headers=self.headers(token), json={
            "scene": "chat", "instance_id": instance["id"],
            "fallback_instance_id": instance["id"]})
        self.assertEqual(response.status_code, 400)

    def test_routes_expose_effective_model_for_page(self):
        # 页面要显示"当前实际生效的模型"，主用不可用时与配置的主用不同
        token = self.token()
        rows = self.client.get(f"{PREFIX}/models/routes", headers=self.headers(token)).json()
        self.assertEqual({r["scene"] for r in rows}, set(registry.SCENES))
        for row in rows:
            self.assertIn("effective_model", row)
            self.assertIn("effective_source", row)

    def test_route_switch_is_recorded_and_effective(self):
        token = self.token()
        provider = self.client.post(f"{PREFIX}/models/providers", headers=self.headers(token), json={
            "name": "p", "kind": "remote", "base_url": "https://x.example/v1"}).json()
        instance = self.client.post(f"{PREFIX}/models/instances", headers=self.headers(token), json={
            "provider_id": provider["id"], "name": "i", "model_id": "switched-model"}).json()
        self.client.put(f"{PREFIX}/models/routes", headers=self.headers(token),
                        json={"scene": "chat", "instance_id": instance["id"]})
        self.assertEqual(registry.resolve("chat", use_cache=False).model, "switched-model")

        changes = self.client.get(f"{PREFIX}/models/changes", headers=self.headers(token)).json()
        self.assertTrue(any(c["action"] == "route" and c["scene"] == "chat" for c in changes))

    def test_delete_instance_in_use_is_rejected(self):
        token = self.token()
        provider = self.client.post(f"{PREFIX}/models/providers", headers=self.headers(token), json={
            "name": "p", "kind": "remote", "base_url": "https://x.example/v1"}).json()
        instance = self.client.post(f"{PREFIX}/models/instances", headers=self.headers(token), json={
            "provider_id": provider["id"], "name": "i", "model_id": "m"}).json()
        self.client.put(f"{PREFIX}/models/routes", headers=self.headers(token),
                        json={"scene": "chat", "instance_id": instance["id"]})
        response = self.client.delete(f"{PREFIX}/models/instances/{instance['id']}",
                                      headers=self.headers(token))
        self.assertEqual(response.status_code, 409)

    def test_connectivity_test_reports_failure_without_raising(self):
        token = self.token()
        provider = self.client.post(f"{PREFIX}/models/providers", headers=self.headers(token), json={
            "name": "p", "kind": "remote", "base_url": "http://127.0.0.1:9/v1"}).json()
        instance = self.client.post(f"{PREFIX}/models/instances", headers=self.headers(token), json={
            "provider_id": provider["id"], "name": "i", "model_id": "m"}).json()
        response = self.client.post(f"{PREFIX}/models/instances/{instance['id']}/test",
                                    headers=self.headers(token))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse(response.json()["ok"])

    def test_instance_kind_must_match_provider(self):
        token = self.token()
        provider = self.client.post(f"{PREFIX}/models/providers", headers=self.headers(token), json={
            "name": "远程端点", "kind": "remote", "base_url": "https://x.example/v1"}).json()
        response = self.client.post(f"{PREFIX}/models/instances", headers=self.headers(token), json={
            "provider_id": provider["id"], "kind": "local", "name": "本地实例", "model_id": "m"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"]["code"], "PROVIDER_KIND_MISMATCH")
        # 类型一致时正常创建
        ok = self.client.post(f"{PREFIX}/models/instances", headers=self.headers(token), json={
            "provider_id": provider["id"], "kind": "remote", "name": "远程实例", "model_id": "m"})
        self.assertEqual(ok.status_code, 201, ok.text)

    def test_non_admin_cannot_write_but_can_read(self):
        admin = self.token()
        self.client.post(f"{PREFIX}/models/providers", headers=self.headers(admin), json={
            "name": "p", "kind": "remote", "base_url": "https://x.example/v1"})
        operator = self.token("operator", "operator123")
        self.assertEqual(self.client.get(f"{PREFIX}/models/providers",
                                         headers=self.headers(operator)).status_code, 200)
        denied = self.client.post(f"{PREFIX}/models/providers", headers=self.headers(operator),
                                  json={"name": "x", "kind": "remote", "base_url": "https://y/v1"})
        self.assertEqual(denied.status_code, 403)
