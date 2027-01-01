"""Extra development-only pairs; unrelated to the new held-out domain."""
from evaluation.dataset import Document, Question

TENANTS = ("repair-nova", "repair-orbit")
# Keys, fact, two site values, plausible distractor, distinct positive phrasings,
# related but intentionally unsupported question.
TOPICS = (
    ("diagnostic", "An initial device diagnostic costs {}.", ("18 credits", "25 credits"),
     "The diagnostic is performed before repairs are quoted.", "What is the initial diagnostic fee?",
     "How much does checking my device for faults cost?", "Is the fee refunded when the repair is approved?"),
    ("turnaround", "Routine screen replacements usually take {}.", ("2 hours", "4 hours"),
     "Replacement screens must be checked for compatibility.", "How long do routine screen replacements take?",
     "When should I expect my cracked display to be fixed?", "What is the price of replacing a screen?"),
    ("warranty", "Repairs include a workmanship warranty of {}.", ("60 days", "90 days"),
     "Warranty requests require the original receipt.", "How long is the workmanship warranty?",
     "For what period are problems with previous repair work covered?", "Does the warranty cover accidental water damage?"),
    ("collection", "Completed devices must be picked up within {}.", ("14 days", "21 days"),
     "The customer receives a collection notification.", "What is the deadline for collecting a repaired device?",
     "How much time do I have to pick up my fixed equipment?", "How much is the late collection charge?"),
    ("contact", "The repair status desk can be reached until {}.", ("5:30 PM", "6:45 PM"),
     "The status desk requires the repair reference.", "When does the repair status desk close?",
     "How late can I call about an ongoing repair?", "What is the repair status desk phone number?"),
    ("loan", "A temporary replacement device may be borrowed for {}.", ("3 days", "5 days"),
     "Temporary devices are subject to availability.", "What is the maximum temporary device loan?",
     "How long can I keep a substitute while mine is repaired?", "Is there a rental charge for a temporary device?"),
    ("backup", "A manual data backup service is priced at {}.", ("35 credits", "47 credits"),
     "Backups require the customer's consent.", "What does a manual data backup cost?",
     "How much do you charge to save my files?", "How long does the data backup take?"),
    ("battery", "Battery replacement appointments are offered every {}.", ("Tuesday", "Thursday"),
     "Customers should bring their device and charger.", "On which day are battery replacement appointments?",
     "What day can I book a new battery fitting?", "What brand of battery is fitted?"),
    ("delivery", "Repaired devices can be delivered within {} of the workshop.", ("8 km", "12 km"),
     "Delivery must be arranged with the status desk.", "What is the maximum delivery radius?",
     "How far away will you deliver my fixed device?", "What does device delivery cost?"),
    ("quote", "A written repair quotation remains valid for {}.", ("7 days", "10 days"),
     "Customers approve quotations before work begins.", "How long is a written repair quote valid?",
     "When does the proposed repair price expire?", "How much does requesting a repair quote cost?"),
    ("recycle", "Unwanted accessories can be dropped off at counter {}.", ("3", "5"),
     "Recycled accessories are sorted by material.", "Which counter accepts unwanted accessories?",
     "Where should I leave old chargers for recycling?", "Are there payments for recycled accessories?"),
    ("assessment", "An advanced circuit assessment requires {} of notice.", ("24 hours", "48 hours"),
     "Circuit assessments require a specialist technician.", "What notice is required for an advanced circuit assessment?",
     "How far ahead should I arrange a circuit check?", "How long does an advanced circuit assessment take?"),
)


def dataset():
    docs, questions = [], []
    for i, tenant in enumerate(TENANTS):
        for key, fact_template, values, distractor, question, paraphrase, missing in TOPICS:
            fact = fact_template.format(values[i])
            doc = Document(tenant, key, "tenant", fact + " " + distractor, fact)
            docs.append(doc)
            for j, query in enumerate((question, paraphrase, missing)):
                questions.append(Question(f"{tenant}-{key}-{j}", tenant, "member", "dev",
                    "hard_missing" if j == 2 else "fact" if j == 0 else "paraphrase", query,
                    (doc.label,) if j != 2 else ()))
    return docs, questions
