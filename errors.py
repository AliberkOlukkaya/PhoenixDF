class ProjectPhoenixError(Exception):
    """Base exception with a safe user-facing message."""


class LLMServiceError(ProjectPhoenixError):
    pass


class RetrievalError(ProjectPhoenixError):
    pass


class AuthorizationError(ProjectPhoenixError):
    pass


class InvalidChatModeError(ProjectPhoenixError):
    pass


class ContextBuildError(ProjectPhoenixError):
    pass
