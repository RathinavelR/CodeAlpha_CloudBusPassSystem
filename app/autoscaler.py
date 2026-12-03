"""Dynamic cloud server auto-scaler and least-connections load balancer."""

from dataclasses import dataclass, field
from threading import Lock
from typing import Dict, List, Optional


@dataclass
class ServerNode:
    node_id: str
    status: str = "HEALTHY"  # HEALTHY | DRAINING | FAILED
    active_connections: int = 0
    total_requests_served: int = 0
    cpu_load_pct: float = 15.0


class DynamicAutoScaler:
    """
    Simulates and manages horizontal server provisioning between min_replicas and max_replicas.
    Scales up automatically during high-traffic spikes and routes traffic across healthy nodes.
    """

    def __init__(
        self,
        min_replicas: int = 2,
        max_replicas: int = 10,
        scale_up_threshold_pct: float = 70.0,
        scale_down_threshold_pct: float = 25.0,
    ) -> None:
        self.min_replicas = min_replicas
        self.max_replicas = max_replicas
        self.scale_up_threshold_pct = scale_up_threshold_pct
        self.scale_down_threshold_pct = scale_down_threshold_pct
        self._lock = Lock()
        self._next_id = 1
        self.nodes: List[ServerNode] = []
        self.recent_events: List[Dict] = []
        self._ensure_min_replicas()

    def _ensure_min_replicas(self) -> None:
        while len(self.nodes) < self.min_replicas:
            self._provision_node()

    def _provision_node(self) -> ServerNode:
        node = ServerNode(node_id=f"cloud-bus-node-{self._next_id:02d}")
        self._next_id += 1
        self.nodes.append(node)
        return node

    def healthy_nodes(self) -> List[ServerNode]:
        return [n for n in self.nodes if n.status == "HEALTHY"]

    def average_load_pct(self) -> float:
        healthy = self.healthy_nodes()
        if not healthy:
            return 100.0
        return round(sum(n.cpu_load_pct for n in healthy) / len(healthy), 1)

    def dispatch_request(self, load_increment: float = 8.0) -> Dict:
        """Select least-loaded healthy node; auto-provision servers if cluster load exceeds threshold."""
        with self._lock:
            healthy = self.healthy_nodes()
            if not healthy:
                # Self-healing failover: provision emergency replacement
                prev = len(self.nodes)
                replacement = self._provision_node()
                self.recent_events.insert(
                    0,
                    {
                        "action": "FAILOVER",
                        "previous_replicas": prev,
                        "new_replicas": len(self.nodes),
                        "load_pct": 100.0,
                        "reason": f"All nodes unhealthy; provisioned replacement {replacement.node_id}.",
                    },
                )
                healthy = [replacement]

            target = min(healthy, key=lambda n: (n.active_connections, n.cpu_load_pct))
            target.active_connections += 1
            target.total_requests_served += 1
            target.cpu_load_pct = min(98.0, round(target.cpu_load_pct + load_increment, 1))

            scaled_event: Optional[Dict] = None
            avg_load = self.average_load_pct()

            # Dynamic scale-up under high traffic
            if avg_load >= self.scale_up_threshold_pct and len(healthy) < self.max_replicas:
                prev = len(healthy)
                # Provision proportional nodes based on load intensity
                needed = 2 if avg_load >= 85.0 and prev + 2 <= self.max_replicas else 1
                for _ in range(needed):
                    new_node = self._provision_node()
                    # Rebalance partial load to newly provisioned server
                    new_node.cpu_load_pct = round(avg_load * 0.45, 1)
                for n in healthy:
                    n.cpu_load_pct = round(n.cpu_load_pct * 0.65, 1)

                scaled_event = {
                    "action": "SCALE_UP",
                    "previous_replicas": prev,
                    "new_replicas": len(self.healthy_nodes()),
                    "load_pct": avg_load,
                    "reason": f"Cluster load reached {avg_load}% (>= {self.scale_up_threshold_pct}%). Provisioned {needed} server(s).",
                }
                self.recent_events.insert(0, scaled_event)

            target.active_connections = max(0, target.active_connections - 1)
            return {
                "node_id": target.node_id,
                "cluster_replicas": len(self.healthy_nodes()),
                "average_load_pct": self.average_load_pct(),
                "scaled_event": scaled_event,
            }

    def cool_down(self) -> Optional[Dict]:
        """Simulate traffic subsiding and scale down idle replicas back toward min_replicas."""
        with self._lock:
            for n in self.nodes:
                n.cpu_load_pct = max(12.0, round(n.cpu_load_pct * 0.35, 1))
            healthy = self.healthy_nodes()
            avg_load = self.average_load_pct()
            if avg_load <= self.scale_down_threshold_pct and len(healthy) > self.min_replicas:
                prev = len(healthy)
                while len(self.healthy_nodes()) > self.min_replicas:
                    # Remove newest idle node
                    for idx in range(len(self.nodes) - 1, -1, -1):
                        if self.nodes[idx].status == "HEALTHY":
                            self.nodes.pop(idx)
                            break
                ev = {
                    "action": "SCALE_DOWN",
                    "previous_replicas": prev,
                    "new_replicas": len(self.healthy_nodes()),
                    "load_pct": avg_load,
                    "reason": f"Traffic cooled to {avg_load}% (<= {self.scale_down_threshold_pct}%). Released idle servers.",
                }
                self.recent_events.insert(0, ev)
                return ev
            return None

    def snapshot(self) -> Dict:
        with self._lock:
            return {
                "min_replicas": self.min_replicas,
                "max_replicas": self.max_replicas,
                "active_healthy_replicas": len(self.healthy_nodes()),
                "average_cpu_load_pct": self.average_load_pct(),
                "nodes": [
                    {
                        "node_id": n.node_id,
                        "status": n.status,
                        "cpu_load_pct": n.cpu_load_pct,
                        "total_requests_served": n.total_requests_served,
                    }
                    for n in self.nodes
                ],
                "recent_scaling_events": self.recent_events[:20],
            }


autoscaler = DynamicAutoScaler()
