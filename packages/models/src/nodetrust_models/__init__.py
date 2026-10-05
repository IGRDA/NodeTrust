"""Public model policy and adopted transport boundary."""

from .allowlist import ProviderAllowlist, ProviderBinding
from .ask_retrieval import retrieve_ask_context
from .assignments import AssignmentRegistry, ModelAssignment, ModelPolicyError
from .cli_harnesses import compile_cli_harness_configs
from .cli_transport import CLIProcessResult, CLIProcessRunner, SubscriptionCLITransport
from .litellm_adapter import LiteLLMTransport
from .port import (
    AuthenticatedProviderAdapter,
    ConfiguredModelPort,
    ModelPort,
    ModelTransport,
)
from .providers import ProviderIdentity
from .recordings import ModelFailure, ModelResponseRecord, ModelTransportFailure

__all__ = [
    "AssignmentRegistry",
    "AuthenticatedProviderAdapter",
    "ConfiguredModelPort",
    "CLIProcessResult",
    "CLIProcessRunner",
    "compile_cli_harness_configs",
    "retrieve_ask_context",
    "LiteLLMTransport",
    "ModelAssignment",
    "ModelFailure",
    "ModelPolicyError",
    "ModelPort",
    "ModelResponseRecord",
    "ModelTransport",
    "ModelTransportFailure",
    "ProviderAllowlist",
    "ProviderBinding",
    "ProviderIdentity",
    "SubscriptionCLITransport",
]

from .workbench import ResearchModels as ResearchModels
from .workbench import configured_catalog as configured_catalog
