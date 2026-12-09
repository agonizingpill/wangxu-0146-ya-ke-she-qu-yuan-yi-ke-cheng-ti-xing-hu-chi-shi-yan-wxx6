"""Operating permissions and route names for the service."""
from domain import workshops, contact_rounds, trial_cards, complaint_counts, reminder_claims

ALL = ('admin', 'operator', 'viewer')
TEAM = ('admin', 'operator')
ADMIN = ('admin',)

OPERATIONS = {
    'register-workshop': (workshops.register, TEAM),
    'revise-workshop': (workshops.revise, TEAM),
    'withdraw-workshop': (workshops.withdraw, ADMIN),
    'browse-workshop': (workshops.browse, ALL),
    'revisions-workshop': (workshops.revisions, TEAM),
    'get-workshop': (workshops.current, ALL),
    'workshop-reminder-budget': (workshops.evaluate, ALL),
    'register-contact-round': (contact_rounds.register, TEAM),
    'revise-contact-round': (contact_rounds.revise, TEAM),
    'withdraw-contact-round': (contact_rounds.withdraw, ADMIN),
    'browse-contact-round': (contact_rounds.browse, ALL),
    'revisions-contact-round': (contact_rounds.revisions, TEAM),
    'get-contact-round': (contact_rounds.current, ALL),
    'household-contact-window': (contact_rounds.evaluate, ALL),
    'register-trial-card': (trial_cards.register, TEAM),
    'revise-trial-card': (trial_cards.revise, TEAM),
    'withdraw-trial-card': (trial_cards.withdraw, ADMIN),
    'browse-trial-card': (trial_cards.browse, ALL),
    'revisions-trial-card': (trial_cards.revisions, TEAM),
    'get-trial-card': (trial_cards.current, ALL),
    'eligible-garden-trial': (trial_cards.evaluate, ALL),
    'register-complaint-count': (complaint_counts.register, TEAM),
    'revise-complaint-count': (complaint_counts.revise, TEAM),
    'withdraw-complaint-count': (complaint_counts.withdraw, ADMIN),
    'browse-complaint-count': (complaint_counts.browse, ALL),
    'revisions-complaint-count': (complaint_counts.revisions, TEAM),
    'get-complaint-count': (complaint_counts.current, ALL),
    'trial-disturbance-status': (complaint_counts.evaluate, ALL),
    'register-reminder-claim': (reminder_claims.register, ADMIN),
    'revise-reminder-claim': (reminder_claims.revise, ADMIN),
    'withdraw-reminder-claim': (reminder_claims.withdraw, ADMIN),
    'browse-reminder-claim': (reminder_claims.browse, ADMIN),
    'revisions-reminder-claim': (reminder_claims.revisions, ADMIN),
    'get-reminder-claim': (reminder_claims.current, ADMIN),
    'claim-garden-contact': (reminder_claims.evaluate, TEAM),
}

# Mutable evidence, revocations and revisions must be checked on every request.
NO_REPLAY = frozenset(OPERATIONS)
