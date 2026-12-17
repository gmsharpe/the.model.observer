"""Pluggable privilege-separated sandbox execution adapters."""

from .aws_fargate import AwsFargateSandboxBackend
from .azure_aca import AzureAcaSandboxBackend
from .base import DiffPayload, ExecReceipt, HmacHttpSandboxClient, SandboxBackend
from .cloudflare_sandbox import CloudflareSandboxBackend
from .e2b_microvm import E2BMicroVMSandboxBackend
from .local_docker import LocalDockerSandboxBackend, is_docker_daemon_available
from .local_isolated import LocalIsolatedSandboxBackend

__all__ = [
    "AwsFargateSandboxBackend",
    "AzureAcaSandboxBackend",
    "CloudflareSandboxBackend",
    "DiffPayload",
    "E2BMicroVMSandboxBackend",
    "ExecReceipt",
    "HmacHttpSandboxClient",
    "LocalDockerSandboxBackend",
    "LocalIsolatedSandboxBackend",
    "SandboxBackend",
    "is_docker_daemon_available",
]
