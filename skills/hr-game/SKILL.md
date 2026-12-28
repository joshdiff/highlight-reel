---
name: hr-game
description: Take one game from footage to a video in DaVinci Resolve with the person in charge — a model scans the clips, the person confirms the plays, names the video, grades the game once and exports; Claude runs everything in between and stops at each of those points. Use for "new game", "review this game", "start the review", "what's next for this game", "make the postgame/weekend/season/recruiting video", "put it in Resolve". Run it again to go on where it stopped. For reels made without the person's review, use /highlight-reel.
---

# hr-game — one game, with the person in charge

$ARGUMENTS

`S=$(dirname "$(find -L ~/.claude/skills ~/.claude/plugins -name hrstate.py -path '*highlight-reel/scripts/*' 2>/dev/null | head -1)")`

## Start here, every time
`python3 $S/game.py "<folder with the clips>"` shows what is done and whose turn it is. Without a folder it lists every reviewed game. Believe it over your memory. No folder given: list the games and the newest folders under the config's `media_root`, and ask which one.

- `NEXT (claude)`: do that step below, then run `game.py` again.
- `NEXT (you)`: **stop.** Say in one or two plain sentences what you need from them, and end your turn. Never do their step.
- `NEXT (wait)`: a scan is running. Wait for it in the background, not with repeated checks.

## What is the person's, always
- Pressing **Start** (it sends the clips to Google Gemini), and every answer on the review page.
- Which video to make, the grade, the edit and the export.
- **Color.** Add no node, LUT, CDL or correction, on a clip, a group or a timeline, unless they ask for it. "It's graded" means the color is done. It isn't a request for anything else.
- **Stills.** Only for a video they say they are about to export, and only when they ask. Never for a whole game, and never for a video that is already exported.

Never change, move, rename or copy the original clips. Never print the Gemini key.

**Gemini costs money.** Say about how much before anything is sent, with the price looked up that day. Do it in step 1 for the scan and the second look together, so that pressing Start is the yes for both, and in step 6 for the vertical framing. A second of video is about 1,450 tokens in the scan and 3,400 in the second look, which only covers goals, shots and unsure plays.

## The steps

**1. Open the review page** (Claude). The folder should be called `YYYY-MM-DD vs Opponent`; the date and the name are used from here on. If it isn't, ask before anything is scanned, and don't rename it yourself.
```
python3 $S/review.py "<folder>" --port 8765        # in the background; another port if that one is taken
```
It needs `GEMINI_API_KEY` in its environment. If only their login shell has it, start it through that shell. Give them the address it prints and leave it running. It makes small copies while they fill in the page.

**2. Fill in the game and press Start** (the person). Tell them:
- which team or player, what both teams wear, and **what each goalkeeper wears in this game** (it changes from game to game, and without the right color the other keeper's saves count as theirs);
- Start sends small copies of every clip, with sound, to Gemini. The second look and the vertical framing later send parts of the same game again.

**3. Second look** (Claude), when the scan is finished. Clips that failed are listed by `game.py`; tell the person and let them press Start again for those.
```
python3 $S/closer.py "<reel folder>" --dry         # how much it will send
python3 $S/closer.py "<reel folder>"
```

**4. Review** (the person). Ask them to answer every goal first: a goal only gets into a video after their yes. Then their keeper's saves, shirt numbers and who made the last pass, and press Finish review. If you know something the page doesn't, such as a goal they mentioned that isn't listed, say so; don't enter it for them. Compare the number of goals with the score if they gave one.

**5. Save to the library** (Claude). Again after every change on the page.
```
python3 $S/moments.py add "<reel folder>"
```

**6. Which video?** (the person): postgame, weekend, season, or recruiting for one player.

**7. Pick the plays** (Claude), then show the running order with the length and who is in each play, and name what was left out and why.
```
python3 $S/moments.py package postgame --game "<YYYY-MM-DD>"        # weekend --from --to · season --from · recruiting --player 22
```

**8. Frame the vertical version** (Claude), if the package has one. LOOK at every picture it writes, and use `--who` or `--strike` where it followed the wrong player or left too early.
```
python3 $S/follow.py "<package>.json" --dry
python3 $S/follow.py "<package>.json"
```

**9. Fill the Resolve project** (the person opens it, Claude fills it). One project per team and season. Ask them to open it and to leave Resolve alone until you say so.
1. Check that the open project is the right one and that nothing is rendering or being edited.
2. **Back it up first:** save it, then export it as `<date time> <project>.drp` beside the season's other files.
3. Run it, and check the result: the timelines, their size, and that no grade changed.
```
python3 $S/resolve_put.py "<package>.json" --project "<name>" --dry
python3 $S/resolve_put.py "<package>.json" --project "<name>"
```
Then put them back on the page and timeline they had open, and tell them they can use Resolve again.

**10. Grade and finish** (the person). One grade per game, in the color group named after the game (Color page, Group Pre-Clip), as the base for every clip; every timeline with clips of that game follows. Clip fixes come after it, on the clip, and Group Post-Clip stays empty. A game already graded in Group Post-Clip stays as it is. Trims, speed changes and music are theirs too.

**11. Extras, only what they ask for** (Claude), for the video they are about to export:
- **Clips that are too dark or burnt out under their grade:** `/hr-grade`, "Clip fixes on top of a person's grade". It lists them, shows before and after, and fixes only the ones they pick.
- **Stills:** only from the plays in the timeline that is being exported; `--sequence` reads them from it as it is cut now. Look at the list from `--dry` first: it also names clips in the timeline that have no play in this package (give another package for those). Resolve can't be used while the pictures are made. Look at every picture, say which are best and which don't work, and let them pick. Then crop those.
  ```
  python3 $S/stills.py "<package>.json" --project "<name>" --out "<folder>" --sequence "<timeline>" --dry
  python3 $S/stills.py "<package>.json" --project "<name>" --out "<folder>" --sequence "<timeline>"
  python3 $S/stills.py crop "<folder>" 01=3 02=1
  ```
- **Cover, opening card, softer screams:** as written in hr-assemble's SKILL.md under "Goals video of a reviewed game". Covers need their yes. A score goes on only if they gave it and want it there.

**12. Export** (the person, from Resolve). If they ask you to do it, confirm the timeline, the format and the folder first, never write over a file, and compare a few frames with the timeline afterwards.

## Done when
The person has exported. Then stop the review page you started (by its process, never someone else's) and say what is left on the computer. Delete nothing without asking.

## Known gaps
- `game.py` can't see into Resolve, so whether a package is in the project, graded or exported has to come from the person.
- The review page doesn't run the second look by itself.
- `stills.py --sequence` doesn't look inside compound or nested clips: name those plays with `--clip`.
