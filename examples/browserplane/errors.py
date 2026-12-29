from canon.errors import Conflict, InvalidArgument, NotFound

from .domain import AgentRunConflictError, AgentRunNotFoundError, UnknownAgentError

not_found = NotFound(AgentRunNotFoundError)
conflict = Conflict(AgentRunConflictError)
unknown_agent = InvalidArgument(UnknownAgentError)
