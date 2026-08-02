#!/usr/bin/env python3
"""Runtime patch for ros_tcp_endpoint under rclpy 7.1.x (Jazzy, 2026 images).

Symptom: the endpoint accepts Unity registrations ("RegisterSubscriber OK")
but never forwards a single ROS message; the main thread spins at ~70% CPU
in MultiThreadedExecutor._wait_for_ready_callbacks.

Root cause (proven live, 2026-08-01, container lotusim:focus-v2):
- nodes added to an already-spinning central executor are never serviced;
- Executor.shutdown() poisons the shared context (RCLError: context invalid)
  so a rebuild-on-change loop is not possible either;
- spinning each node on its own thread with its OWN SingleThreadedExecutor
  works (rclpy.spin_once(node) is not an option: it routes every call to the
  shared global executor, so all but one thread die with "Executor is
  already spinning").

Patch: replace the central executor with per-node daemon spinner threads,
each owning a private SingleThreadedExecutor.
Idempotent. Applies to the INSTALLED package inside the container:
  docker exec regatta python3 /lab/LOTUSim-regatta/scripts/patch_endpoint_executor.py
"""
import re
import sys
from pathlib import Path

TARGET = Path(
    "/lotusim_ws/install/lib/python3.12/site-packages/ros_tcp_endpoint/server.py"
)

NEW_SETUP = '''    def _spin_node(self, node):
        """Spin one node on its own daemon thread.

        rclpy 7.1.x (Jazzy): a central executor never services nodes added
        after spin started, and Executor.shutdown() poisons the shared
        context (RCLError: context is not valid). Per-node spin_once threads
        sidestep both; proven against a live 80 Hz publisher."""
        from rclpy.executors import SingleThreadedExecutor
        def loop(n):
            executor = SingleThreadedExecutor()
            executor.add_node(n)
            while rclpy.ok():
                try:
                    executor.spin_once(timeout_sec=0.1)
                except Exception as e:
                    self.logerr("spinner exited for {}: {}".format(n.get_name(), e))
                    return
        t = threading.Thread(target=loop, args=(node,), daemon=True)
        t.start()

    def setup_executor(self):
        self._spin_node(self)
        # Park the main thread; the per-node daemon threads do the work.
        threading.Event().wait()
'''

OLD_UNREGISTER = """\
        if old_node is not None:
            old_node.unregister()
            if self.executor is not None:
                self.executor.remove_node(old_node)"""
NEW_UNREGISTER = """\
        if old_node is not None:
            old_node.unregister()"""


def patch_source(src: str) -> str:
    src, setup_count = re.subn(
        r"    def setup_executor\(self\):.*?(?=    def unregister_node)",
        NEW_SETUP + "\n",
        src,
        count=1,
        flags=re.S,
    )
    if setup_count != 1:
        raise RuntimeError(f"expected 1 setup_executor site, got {setup_count}")

    src, add_node_count = re.subn(
        r"^        if self\.tcp_server\.executor is not None:\n"
        r"            self\.tcp_server\.executor\.add_node\((new_\w+)\)$",
        r"        self.tcp_server._spin_node(\1)",
        src,
        flags=re.M,
    )
    if add_node_count != 4:
        raise RuntimeError(
            f"expected 4 add_node sites, got {add_node_count}"
        )

    unregister_count = src.count(OLD_UNREGISTER)
    if unregister_count != 1:
        raise RuntimeError(
            f"expected 1 unregister_node site, got {unregister_count}"
        )
    src = src.replace(OLD_UNREGISTER, NEW_UNREGISTER, 1)
    compile(src, str(TARGET), "exec")
    return src


def main() -> int:
    src = TARGET.read_text(encoding="utf-8")
    if "_spin_node" in src:
        print("already patched")
        return 0

    src = patch_source(src)
    TARGET.write_text(src, encoding="utf-8")
    print("patched OK (4 spinner sites)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
