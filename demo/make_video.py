"""Build demo/accessworks-demo.mp4 from the result files. Needs Google Chrome, ffmpeg and macOS `say`.

Run after: tools/gap.py, tools/nyc_holdout.py, tools/nyc_followup.py and `python3 -m accessworks nyc ... --out out/nyc.json`.
"""
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlencode

HERE = Path(__file__).parent
ROOT, BUILD = HERE.parent, HERE / "build"
sys.path.insert(0, str(ROOT))
from accessworks.model import load_network
from accessworks.report import _lines, _step_free_kind
from accessworks.router import Router

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
NAMES = {"accessworks": "AccessWorks", "busiest_station": "Busiest station first", "longest_outage": "Longest outage first",
         "hours_times_riders": "Hours out × riders", "random": "Random"}
K = 10


def data():
    net, held = load_network(ROOT / "out" / "nyc.json"), json.loads((ROOT / "docs" / "nyc_holdout.json").read_text())
    gap = json.loads((ROOT / "docs" / "gap.json").read_text())["summary"]["new elevators"]
    station, name, router = {e.id: e.station for e in net.elevators}, {s.id: s.name for s in net.stations}, Router(net)
    top = []
    for step in held["ranked"]:
        for s in dict.fromkeys(station[e] for e in step["elevators"]):
            if s not in [t["station"] for t in top]:
                top.append(dict(station=s, name=name[s]))
    score = held["budgets"][str(K)]["restored_in_score_period"]
    later = json.loads((ROOT / "docs" / "nyc_followup.json").read_text())["only_failures_that_began_later"]
    names = NAMES | {"busiest_one_per_station": "Busiest, one per station"}
    return dict(fresh=[[n, later[m], m == "accessworks"] for m, n in names.items() if m in later],
                fresh_all=later["everything_repaired"], stations=[dict(id=s.id, x=s.x, y=s.y, step_free=_step_free_kind(router, s.id)) for s in net.stations],
                lines=_lines(net), top=top[:6], gap=gap, k=K, riders=held["riders_per_morning"],
                total=sum(held["riders_per_morning"].values()),
                bars=[[n, score[m], m == "accessworks"] for m, n in NAMES.items()])


def scenes(d):
    ours = d["bars"][0][1]
    rival, best = max((r for r in d["bars"][1:]), key=lambda r: r[1])[:2]
    verdict = f"On later weeks, its ten picks brought back {ours / best:.1f} times as many trips as the best simple rule."
    new = f"Part of that was one long outage. Of trips lost to new failures, it caught {100 * d['fresh'][0][1] / d['fresh_all']:.0f} percent."
    made = "Made-up example"
    return [
        ("trip", (0, 1, 2), "Without stairs, a subway trip needs a working elevator at both ends.", ""),
        ("trip", (3,), "If one breaks, the whole trip is gone, even though the train still runs.", ""),
        ("ask", (0,), "A city can't fix everything at once. So which repairs matter most?", ""),
        ("pair", (0, 1, 2, 3), "Some elevators are useless alone. AccessWorks tests them together.", made),
        ("gap", (0,), f"When building new ones, one at a time gets {100 * (1 - d['gap']['greedy_single']['mean_gap']):.0f} percent of "
                      f"the best. In groups, {100 * (1 - d['gap']['greedy_bundle']['mean_gap']):.0f} percent.", "Made-up cities"),
        ("map", (0,), "For New York, it follows the real timetable, door to door, without stairs.", "Real records"),
        ("picks", (0,), "It replays past outages and ranks the elevators that cost the most trips.", "Real records"),
        ("result", (0,), verdict, "Real records"),
        ("fresh", (0,), new, "Real records"),
        ("limits", (0,), "It has limits. The records have not been checked on site, and it is not travel advice.", ""),
        ("end", (0,), "AccessWorks. Fix the elevators that open the most journeys.", ""),
    ]


def run(*args):
    return subprocess.run([str(a) for a in args], check=True, capture_output=True, text=True).stdout


def main():
    BUILD.mkdir(exist_ok=True)
    d = data()
    page = BUILD / "scenes.html"
    page.write_text((HERE / "scenes.html").read_text().replace("/*DATA*/null", json.dumps(d)))
    plan = scenes(d)

    def shot(job):
        i, k, scene, step, cap, tag = job
        run(CHROME, "--headless", "--disable-gpu", "--hide-scrollbars", f"--user-data-dir={BUILD}/chrome{i}-{k}", "--window-size=1280,720",
            f"--screenshot={BUILD}/{i:02d}-{k}.png", page.as_uri() + "#" + urlencode(dict(s=scene, k=step, c=cap, t=tag)))

    def speak(job):
        i, cap = job
        run("say", "-v", "Samantha", "-r", "172", "-o", BUILD / f"{i:02d}.aiff", cap)

    with ThreadPoolExecutor(3) as pool:
        list(pool.map(shot, [(i, k, s, step, cap, tag) for i, (s, steps, cap, tag) in enumerate(plan) for k, step in enumerate(steps)]))
        list(pool.map(speak, [(i, cap) for i, (_, _, cap, _) in enumerate(plan)]))
    clips = []
    for i, (_, steps, _, _) in enumerate(plan):
        voice = float(run("ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", BUILD / f"{i:02d}.aiff"))
        length = voice + 1.1
        each = length / len(steps)
        args, joined = [], ""
        for k in range(len(steps)):
            args += ["-loop", "1", "-t", f"{each:.3f}", "-i", BUILD / f"{i:02d}-{k}.png"]
            joined += f"[{k}:v]"
        fade = f",fade=t=in:st=0:d=0.25,fade=t=out:st={length - .25:.3f}:d=0.25"
        run("ffmpeg", "-y", *args, "-i", BUILD / f"{i:02d}.aiff", "-filter_complex",
            f"{joined}concat=n={len(steps)}:v=1,fps=30,format=yuv420p{fade}[v];[{len(steps)}:a]adelay=350:all=1,apad[a]",
            "-map", "[v]", "-map", "[a]", "-t", f"{length:.3f}", "-c:v", "libx264", "-crf", "20", "-c:a", "aac", "-ar", "44100", "-ac", "1",
            BUILD / f"{i:02d}.mp4")
        clips.append(f"file '{i:02d}.mp4'")
    (BUILD / "list.txt").write_text("\n".join(clips))
    run("ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", BUILD / "list.txt", "-c", "copy", "-map_metadata", "-1", "-movflags", "+faststart",
        HERE / "accessworks-demo.mp4")
    print(run("ffprobe", "-v", "error", "-show_entries", "format=duration,size", "-of", "default=nw=1", HERE / "accessworks-demo.mp4"))


if __name__ == "__main__":
    main()
