#!/usr/bin/env python3
"""
Tests for renewing an expired Claude login before model discovery.

Discovery only READ the access token, which lives about 8 hours. If nothing ran
the CLI in that window, discovery 401ed until a completion happened to arrive,
and after a restart the service offered only the static seed: every newer model
answered 404 through skgateway (seen on noroc2027, 2026-12-28 to 12-30).

No network and no real login: the credentials file is a temp file, and both the
CLI turn and the Anthropic client are stubbed.
"""
import asyncio
import json
import os
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import server

HOUR = 3600


class LoginRenewalTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.creds = os.path.join(tmp.name, "creds.json")
        self.turns = []          # CLI turns spent on renewal
        self.tokens = []         # tokens discovery presented
        self.rejected = set()    # tokens the API answers with 401
        self.cli_renews = True

        models = set(server.VALID_MODELS)
        self.addCleanup(lambda: (server.VALID_MODELS.clear(), server.VALID_MODELS.update(models)))
        env = {k: v for k, v in os.environ.items()
               if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
        for patch in (
            mock.patch.object(server, "CREDS_PATH", self.creds),
            mock.patch.object(server, "_last_renewal_attempt", 0.0),
            mock.patch.object(server, "_discovery_ok", False),
            mock.patch.object(server, "_discovery_error", None),
            mock.patch.object(server, "_last_model_refresh", 0.0),
            mock.patch.object(server, "_run_claude_cli", self._cli),
            mock.patch.object(server.anthropic_sdk, "AsyncAnthropic", self._client),
            mock.patch.dict(os.environ, env, clear=True),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def _login(self, token, expires_in, refresh="r"):
        oauth = {"accessToken": token, "expiresAt": int((time.time() + expires_in) * 1000)}
        if refresh:
            oauth["refreshToken"] = refresh
        with open(self.creds, "w") as f:
            json.dump({"claudeAiOauth": oauth}, f)

    async def _cli(self, model, system, content, *a, **kw):
        self.turns.append(model)
        await asyncio.sleep(0.01)
        if self.cli_renews:
            self._login("new", 8 * HOUR)
        return "ok", [], {}

    def _client(self, auth_token):
        async def listing(limit):
            self.tokens.append(auth_token)
            if auth_token in self.rejected:
                raise server.anthropic_sdk.AuthenticationError(
                    "expired", response=mock.Mock(status_code=401, headers={}), body=None)
            return SimpleNamespace(data=[SimpleNamespace(id="claude-brand-new")])
        return SimpleNamespace(models=SimpleNamespace(list=listing))

    async def test_expired_login_is_renewed_before_asking(self):
        self._login("old", -HOUR)
        await server._refresh_models()
        self.assertEqual(len(self.turns), 1)
        self.assertEqual(self.tokens, ["new"])
        self.assertEqual(server.VALID_MODELS, {"claude-brand-new"})
        self.assertTrue(server._discovery_ok)

    async def test_valid_login_spends_no_turn(self):
        self._login("good", HOUR)
        await server._refresh_models()
        self.assertEqual(self.turns, [])
        self.assertEqual(self.tokens, ["good"])

    async def test_rejected_login_is_renewed_and_retried_once(self):
        """The API can refuse a token the file still calls valid."""
        self._login("revoked", HOUR)
        self.rejected = {"revoked"}
        await server._refresh_models()
        self.assertEqual(len(self.turns), 1)
        self.assertEqual(self.tokens, ["revoked", "new"])
        self.assertTrue(server._discovery_ok)

    async def test_no_refresh_token_never_spends_a_turn(self):
        """chiap01 mirrors chiap08's login without its refresh token."""
        self._login("mirrored", -HOUR, refresh=None)
        self.rejected = {"mirrored"}
        await server._refresh_models()
        self.assertEqual(self.turns, [])
        self.assertFalse(server._discovery_ok)

    async def test_api_key_host_never_spends_a_turn(self):
        """With an API key the CLI bills the key and leaves the login alone."""
        self._login("old", -HOUR)
        self.rejected = {"old"}
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "x"}):
            await server._refresh_models()
        self.assertEqual(self.turns, [])

    async def test_failed_renewal_is_not_repeated_per_request(self):
        """/v1/models triggers a refresh whenever the list is stale. A dead login
        must not turn that into one CLI turn per caller."""
        self._login("old", -HOUR)
        self.rejected = {"old"}
        self.cli_renews = False
        await asyncio.gather(*(server._refresh_models() for _ in range(5)))
        await server._refresh_models()
        self.assertEqual(len(self.turns), 1)
        self.assertFalse(server._discovery_ok)
        self.assertTrue(server._discovery_error)

    async def test_failure_after_success_is_reported(self):
        """/health kept saying ok after the first success, however long ago."""
        self._login("good", HOUR)
        await server._refresh_models()
        self.assertTrue(server._discovery_ok)
        self._login("gone", HOUR, refresh=None)
        self.rejected = {"gone"}
        await server._refresh_models()
        self.assertFalse(server._discovery_ok)
        self.assertEqual(server.VALID_MODELS, {"claude-brand-new"})


if __name__ == "__main__":
    unittest.main()
