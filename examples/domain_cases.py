"""Independent expected results. These are test inputs, never compiler plugins."""

from copy import deepcopy


def scenarios():
    def run(action, result="ok", actor=None, **args):
        return dict(action=action, result=result, actor=actor, args=args)

    def book(key, start, end, room=1, guest=1, party=2, result="ok"):
        return run(
            "reserve", result, key=key, start=start, end=end, room=room, guest=guest, party=party
        )

    def leave(key, start, end):
        return run("submit", key=key, start=start, end=end, employee=1)

    def approve(key, result="ok", reviewer=2):
        return run("approve", result, key=key, reviewer=reviewer)

    def prescribe(key, start, end, visit=10, drug=7, result="ok"):
        return run("prescribe", result, key=key, start=start, end=end, drug=drug, visit=visit)

    def upload(key, title, size, actor=1, folder=10, result="ok"):
        return run("upload", result, actor, key=key, title=title, size=size, folder=folder)

    return {
        "reservation": [
            book(1, 100, 160),
            book(2, 160, 220, guest=2),
            book(3, 105, 140, guest=3, result="noDoubleBooking"),
            book(3, 120, 160, room=2, result="guestAvailable"),
            book(3, 100, 100, result="chronology"),
            book(3, 220, 500, result="maxDuration"),
            book(3, 220, 250, party=5, result="fitsRoom"),
            run("resize", "capacity", key=1, seats=1),
            run("reschedule", "noDoubleBooking", key=1, start=101),
            run("reschedule", key=1, start=40),
            run("cancel", key=1),
            run("cancel", "once", key=1),
            book(3, 40, 100),
            run("purge", key=1),
            run("resize", key=1, seats=2),
        ],
        "hr": [
            leave(1, 10, 16),
            approve(1, "independentReview", 1),
            approve(1),
            approve(1, "onlyPending"),
            leave(2, 14, 17),
            approve(2, "noOverlap"),
            leave(3, 20, 25),
            approve(3, "withinQuota"),
            run("setQuota", "withinQuota", key=1, days=5),
            run("withdraw", key=1),
            approve(3),
            run("purge", key=1),
            run("setQuota", key=1, days=5),
            run("submit", "Leave.days", key=4, employee=1, start=20, end=10),
        ],
        "health": [
            run("record", key=30, patient=2, day=30),
            prescribe(1, 9, 12, result="afterVisit"),
            prescribe(1, 10, 15),
            prescribe(2, 13, 15, result="noDuplicate"),
            prescribe(2, 15, 18),
            prescribe(3, 10, 15, visit=20),
            prescribe(4, 15, 12, result="treatmentPeriod"),
            run("extend", "noDuplicate", key=1, end=16),
            run("extend", "onlyLonger", key=1, end=14),
            run("stop", key=2),
            run("extend", key=1, end=16),
            run("correctDate", "afterVisit", key=10, day=11),
            run("correctDate", key=10, day=9),
            run("record", "reference", key=31, patient=99, day=10),
        ],
        "logistics": [
            run("ship", "inStock", key=1, sku=1, qty=11),
            run("ship", key=1, sku=1, qty=5),
            run("returnGoods", "sameSku", key=1, sku=2),
            run("purge", "inactive", key=1),
            run("resize", "withinCapacity", sku=1, capacity=4),
            run("resize", sku=1, capacity=6),
            run("returnGoods", "withinCapacity", key=1, sku=1),
            run("resize", sku=1, capacity=12),
            run("returnGoods", key=1, sku=1),
            run("returnGoods", "onlyOnce", key=1, sku=1),
            run("purge", key=1),
            run("restock", "withinCapacity", sku=1, qty=3),
            run("restock", sku=1, qty=2),
        ],
        "saas": [
            run("createFolder", actor=1, key=11),
            upload(1, 7, 60),
            upload(2, 7, 30, result="uniqueTitle"),
            upload(2, 8, 45, result="storageQuota"),
            upload(2, 7, 40, folder=11),
            upload(3, 7, 100, actor=2, folder=20),
            upload(4, 9, 1, folder=20, result="isolation.Folder.read"),
            run("move", "isolation.Folder.read", 1, key=1, folder=20),
            run("move", "uniqueTitle", 1, key=1, folder=11),
            run("rename", actor=1, key=1, title=8),
            run("move", actor=1, key=1, folder=11),
            run("deleteFile", "isolation.Document.read", 2, key=1),
            run("resizePlan", "storageQuota", 1, key=1, quota=99),
            run("deleteFile", actor=1, key=2),
            run("resizePlan", actor=1, key=1, quota=60),
            run("rename", "scope", None, key=1, title=9),
        ],
    }


# Each mutation changes a declaration, while keeping the stated contract.
MUTATIONS = {
    "reservation": [
        ("reschedule.write.Booking.update.end", "start + 1", "unsafe_action"),
        ("reserve.write.Booking.insert.room", "guest", "unit"),
    ],
    "hr": [
        ("approve.write.Leave.update.days", "1", "unsafe_action"),
        ("submit.write.Leave.insert.status", "1", "unsafe_action"),
    ],
    "health": [
        ("prescribe.write.Prescription.insert.patient", "1", "unsafe_action"),
        ("extend.write.Prescription.update.drug", "99", "unsafe_action"),
    ],
    "logistics": [
        ("ship.write.Stock.update.available", "Stock.available + qty", "unsafe_action"),
        ("returnGoods.write.Stock.update.available", "Stock.available", "unsafe_action"),
    ],
    "saas": [
        ("createFolder.write.Folder.insert.tenant", "actor + 1", "unsafe_action"),
        ("move.write.Document.update.size", "1", "unsafe_action"),
    ],
}


def mutate(source, path, value):
    spec = deepcopy(source)
    node = spec["actions"]
    *keys, key = path.split(".")
    for k in keys:
        node = node[k]
    node[key] = value
    return spec
