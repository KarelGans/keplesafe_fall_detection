// What the phone says, and the short label it shows for each state. The same sentences as the
// real server (server/keplesafe/messages.py, docs/REQUIREMENTS.md §5.1 and §5.3).
// The first question and the escalation announcement are fixed sentences (AGT-4).

export const SAY = {
  askFirst: "Possible fall detected. Are you OK? Say 'I'm OK', or say 'Help'.",
  askReminder: "I did not hear you. If you are OK, say 'I'm OK'. If you need help, say 'Help'.",
  askSorry: "Sorry, I did not catch that. Say 'I'm OK', or say 'Help'.",
  askAfterNoMovement: "I have not seen you move. Are you OK? Say 'I'm OK', or say 'Help'.",
  getUp: "Can you get up by yourself? Say 'Yes' or 'No'.",
  getUpSorry: "Sorry, I did not catch that. Can you get up by yourself? Say 'Yes' or 'No'.",
  moveCheck: "OK. I will keep watching for a few minutes.",
  closedOk: "Thank you. I will keep watching over you.",
  closedUp: "OK. I will let your family know.",
  familyCheck: "OK. I will let your family know.",
  escalate: "I am calling the hospital and your family now. Please stay still.",
  helpConnected: "Help is on the way. Please stay still.",
  resolved: "Your helper has closed this alert.",
};

export const LABEL = {
  asking: "Waiting for your answer",
  get_up: "Waiting for your answer",
  move_check: "Checking for movement",
  escalated: "Calling your family and the hospital",
  closed: "All clear",
  family_only: "Calling your family",
  resolved: "All clear",
};
