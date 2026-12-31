"""Click-to-speech responsiveness contracts.

The interactive read path and background page prefetch must not share one
Edge connection lifecycle. A click that supersedes a prefetch cancels that
prefetch; on a shared pool the cancellation closed the warm WebSocket the next
interactive read then had to rebuild (~1s+ measured). Prefetch workers
therefore run on a dedicated background pool.
"""
import unittest
from unittest import mock

from popup import speech_worker as sw


class PriorityPoolRoutingTests(unittest.TestCase):
    def test_context_var_selects_background_pool(self):
        token = sw._POOL_KIND.set("background")
        try:
            self.assertIs(
                sw._edge_pool_for_context(), sw._EDGE_POOL_BACKGROUND)
        finally:
            sw._POOL_KIND.reset(token)
        self.assertIs(sw._edge_pool_for_context(), sw._EDGE_POOL)

    def test_interactive_and_background_pools_are_distinct(self):
        self.assertIsNot(sw._EDGE_POOL, sw._EDGE_POOL_BACKGROUND)

    def test_interactive_pool_keeps_connection_warm_across_reading_pauses(self):
        # Was 300s: a reader on one dense page for >5 minutes then clicked a
        # word and paid a cold handshake. Keep the socket warm for a session.
        self.assertGreaterEqual(sw._EdgeConnectionPool._IDLE_SECONDS, 1800.0)

    def _run_worker_and_capture_kind(self, **worker_kwargs):
        seen = {}

        async def fake_run_synthesis(self):
            seen["kind"] = sw._POOL_KIND.get()

        worker = sw.SpeechWorker(
            "Bonjour le monde, ceci est une phrase de test.",
            target_language="fr",
            continuous_stream=True,
            stream_audio=False,
            **worker_kwargs,
        )
        with mock.patch.object(sw, "speech_available", return_value=True), \
                mock.patch.object(sw, "_prune_cache"), \
                mock.patch.object(
                    sw.SpeechWorker, "_run_synthesis", fake_run_synthesis):
            worker.run()
        return seen.get("kind")

    def test_prefetch_only_worker_runs_on_background_pool(self):
        kind = self._run_worker_and_capture_kind(prefetch_only=True)
        self.assertEqual(kind, "background")

    def test_normal_worker_runs_on_interactive_pool(self):
        kind = self._run_worker_and_capture_kind(prefetch_only=False)
        self.assertEqual(kind, "interactive")


if __name__ == "__main__":
    unittest.main()
