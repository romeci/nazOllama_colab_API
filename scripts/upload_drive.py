"""Upload independente do dashboard: envia URL -> Google Drive com log de progresso."""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import gdrive  # noqa: E402


def main():
    url = sys.argv[1]
    name = sys.argv[2]
    log = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "upload.log")
    state = {"bytes": 0, "total": 0}

    def progress(done, total):
        state["bytes"] = done
        state["total"] = total
        with open(log, "w") as f:
            f.write("%s %d/%d\n" % (name, done, total))

    with open(log, "w") as f:
        f.write("%s starting\n" % name)
    res = gdrive.upload_url(url, name, progress)
    with open(log, "w") as f:
        f.write("%s DONE id=%s\n" % (name, res.get("id")))


if __name__ == "__main__":
    main()
