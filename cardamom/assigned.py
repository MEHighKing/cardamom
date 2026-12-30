"""Works out who has assigned you a card since last time."""


def newest(events, since=""):
    """The time to remember, so the next check starts from here."""
    return max([event["created_at"] for event in events] + [since])


def assigned_to_me(events, me, since):
    """[(who, card)], oldest first: cards other people gave you after `since`."""
    found = {}
    for event in sorted(events, key=lambda event: event["created_at"]):
        card = event.get("eventable") or {}
        if event["created_at"] <= since or event.get("eventable_type") != "Card" or (
                event["creator"]["id"] == me):
            continue
        given = event["action"] == "card_assigned" and me in (
            (event.get("particulars") or {}).get("assignee_ids") or [])
        # A card can also be created with you already on it.
        given = given or event["action"] == "card_published"
        # The card is shown as it is now, so this drops ones taken back or finished since.
        still = me in [user["id"] for user in card.get("assignees") or []] or (
            card.get("has_more_assignees") and event["action"] == "card_assigned")
        if given and still and not card.get("closed"):
            found.pop(card["id"], None)
            found[card["id"]] = (event["creator"]["name"], card)
    return list(found.values())


def wording(assigned):
    """(title, body) for one notification covering every card in the list."""
    if len(assigned) == 1:
        who, card = assigned[0]
        return f"{who} assigned you a card", f"{card['title']}\n{card['board']['name']}"
    people = {who for who, _card in assigned}
    who = people.pop() if len(people) == 1 else "Your team"
    titles = [f"• {card['title']}" for _who, card in assigned[-4:]]
    if len(assigned) > 4:
        titles.append(f"and {len(assigned) - 4} more")
    return f"{who} assigned you {len(assigned)} cards", "\n".join(titles)
