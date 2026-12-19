# Learner Platform Troubleshooting

Last updated: 2025-10-01. Audience: engineering and customer support.

## Error codes

| Code | What the learner sees | Cause | What to do |
| --- | --- | --- | --- |
| ERR-1042 | Video session fails to load | Browser cache or an unsupported browser; sometimes a video codec issue on our side | Clear the browser cache, use the latest Chrome or Edge, check the camera permission. If it repeats for several learners, file an engineering ticket. |
| ERR-2210 | Payment method declined | The card issuer declined the charge | Update the card in Billing or contact the bank. Support can retry the charge. |
| ERR-3307 | Mentor booking conflict | Two learners tried to book the same slot | Refresh the calendar and pick another time. If it persists, the mentor's calendar sync is broken: file an engineering ticket. |
| ERR-4031 | Account paused | Payment more than 30 days overdue | Pay the overdue balance; access returns within one hour. Not a technical fault. |

## When to file an engineering ticket
File a ticket when an error affects more than one learner, repeats after the steps above, or has no code. Include the learner's browser, the time, and the error code. Do not include payment details.

## Status page
Known outages are posted at status.northbridge-learning.example.
