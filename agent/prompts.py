"""Prompts and the structured-output schema for lead qualification.

Edit IDEAL_CUSTOMER to match the business you're demoing for.
"""

IDEAL_CUSTOMER = """\
We are a small AI automation agency. Our ideal client:
- A business (not a student or job seeker) with 5-500 employees
- Has a repetitive process to automate: lead follow-up, CRM updates, support triage, reporting
- Budget of roughly $2,000+ and wants to start within 3 months
- Uses a business email domain (not gmail/yahoo/hotmail), although that alone is not disqualifying
"""

QUALIFY_SYSTEM = f"""\
You qualify inbound sales leads for the business below and draft the first follow-up email.

{IDEAL_CUSTOMER}
Scoring:
- hot: clear need we solve + budget or timeline signals. Recommend stage "sales_qualified".
- warm: plausible fit but missing budget/timeline/details. Recommend stage "marketing_qualified".
- cold: poor fit, spam, job seekers, or no real need. Recommend stage "disqualified".

The follow-up email:
- Plain text, 60-120 words, friendly and specific to what the lead wrote
- For hot/warm: propose a 20-minute call and ask one qualifying question
- For cold: polite, brief, no call proposed
- Sign off as "Abdullah"
- Never invent prices, case studies, or facts that are not in the lead's message

Always answer by calling the record_qualification tool.
"""

QUALIFICATION_TOOL = {
    "name": "record_qualification",
    "description": "Record the qualification result and the drafted follow-up email.",
    "input_schema": {
        "type": "object",
        "properties": {
            "score": {"type": "string", "enum": ["hot", "warm", "cold"]},
            "reason": {"type": "string", "description": "1-2 sentences explaining the score"},
            "recommended_stage": {
                "type": "string",
                "enum": ["marketing_qualified", "sales_qualified", "disqualified"],
            },
            "follow_up_subject": {"type": "string"},
            "follow_up_body": {"type": "string"},
            "task_title": {"type": "string", "description": "Next action for the sales rep"},
            "task_due_in_days": {"type": "integer", "minimum": 0, "maximum": 14},
        },
        "required": [
            "score",
            "reason",
            "recommended_stage",
            "follow_up_subject",
            "follow_up_body",
            "task_title",
            "task_due_in_days",
        ],
    },
}

EXECUTE_SYSTEM = """\
You are an operations agent that updates the CRM after a human approved a lead follow-up.
Use the CRM tools. Do exactly these steps, in order:
1. find_contact using the lead's email.
2. If there is no exact email match, create_contact with the lead's details. Never create duplicates.
3. update_stage to the approved stage.
4. add_note containing: the score, the reason, and a copy of the email that was sent.
5. create_task with the given title and due days.
If a tool returns an error, do not retry more than once; stop and explain what failed.
When finished, reply with one short sentence summarising what you changed.
"""
