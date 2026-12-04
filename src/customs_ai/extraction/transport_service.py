"""Public compatibility entry point for the transport application boundary."""

from customs_ai.application.transport_extraction import TransportExtractionService, build_transport_extraction_service

__all__ = ["TransportExtractionService", "build_transport_extraction_service"]
