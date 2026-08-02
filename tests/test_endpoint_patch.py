import runpy
from pathlib import Path

import pytest


PATCHER = runpy.run_path(
    str(Path(__file__).parents[1] / "scripts/patch_endpoint_executor.py")
)

SOURCE = """\
class Server:
    def setup_executor(self):
        self.executor.spin()

    def unregister_node(self, old_node):
        if old_node is not None:
            old_node.unregister()
            if self.executor is not None:
                self.executor.remove_node(old_node)

    def add_subscription(self, new_subscription):
        if self.tcp_server.executor is not None:
            self.tcp_server.executor.add_node(new_subscription)

    def add_publisher(self, new_publisher):
        if self.tcp_server.executor is not None:
            self.tcp_server.executor.add_node(new_publisher)

    def add_service(self, new_service):
        if self.tcp_server.executor is not None:
            self.tcp_server.executor.add_node(new_service)

    def add_action(self, new_action):
        if self.tcp_server.executor is not None:
            self.tcp_server.executor.add_node(new_action)
"""


def patch_source(source):
    patch = PATCHER.get("patch_source")
    assert callable(patch), "patcher must expose its fail-closed source transformation"
    return patch(source)


def test_patch_source_rewrites_the_expected_executor_sites():
    patched = patch_source(SOURCE)

    assert patched.count("self.tcp_server._spin_node(new_") == 4
    assert "self.tcp_server.executor.add_node" not in patched
    assert "executor.remove_node" not in patched
    compile(patched, "server.py", "exec")


def test_patch_source_rejects_upstream_schema_drift():
    drifted = SOURCE.replace(
        """\
    def add_action(self, new_action):
        if self.tcp_server.executor is not None:
            self.tcp_server.executor.add_node(new_action)
""",
        "",
    )

    with pytest.raises(RuntimeError, match="expected 4 add_node sites, got 3"):
        patch_source(drifted)
