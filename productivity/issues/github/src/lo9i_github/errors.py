class GitHubError(Exception):
    """A message for the user (and the agent) about what went wrong."""


class RefusedError(GitHubError):
    """GitHub refused the credentials (401)."""


class NotFoundError(GitHubError):
    """GitHub found nothing there (404), or the account can't see it."""
