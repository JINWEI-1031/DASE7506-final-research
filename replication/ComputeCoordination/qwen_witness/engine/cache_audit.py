"""Original VersionPushRun extracted from resource/cache_audit.py."""

from .simulation import OTHER, Run, wire_bid


class VersionPushRun(Run):
    """Same local optimizers plus a common versioned publication rule."""

    def __init__(self, case, policy, parser, budget):
        super().__init__(case, policy, parser, budget)
        self.announced_versions = {}

    def sync(self, bid):
        if self.is_fresh(bid):
            self.cache[bid.user] = bid
            self.log("cache_sync", user=bid.user, revision=bid.revision)

    def send(self, sender, receiver, kind, payload, action):
        if kind != "direct_query":
            return super().send(sender, receiver, kind, payload, action)
        bid = self.local[sender]

        def deliver_with_quote():
            self.sync(bid)
            action()

        sent = super().send(sender, receiver, kind, payload, deliver_with_quote)
        if sent:
            self.announced_versions[sender] = bid.revision
        return sent

    def trigger(self, updates):
        if self.now == 0:
            self.announced_versions.update(self.revisions)
            return
        super().trigger(updates)
        for notice in updates:
            if self.announced_versions.get(notice.user) == notice.revision:
                continue
            bid = self.local[notice.user]
            if self.send(bid.user, OTHER[bid.user], "cache_push", wire_bid(bid),
                         lambda published=bid: self.sync(published)):
                self.announced_versions[bid.user] = bid.revision
