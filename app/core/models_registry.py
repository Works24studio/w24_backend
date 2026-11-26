from app.core.database import Base  # noqa: F401

# Module models will be imported here module-by-module:
# from app.modules.auth.models import User, AuditLog

from app.modules.auth.models import AuditLog, User  # noqa: F401
from app.modules.talent.models import TalentProfile  # noqa: F401
from app.modules.organizations.models import Organization, OrgMember  # noqa: F401
from app.modules.listings.models import ApplicationProposal, Listing  # noqa: F401
from app.modules.search.models import SavedTalentSearch, TalentPIIUnlock  # noqa: F401
from app.modules.messaging.models import ConversationThread, Message, Notification  # noqa: F401