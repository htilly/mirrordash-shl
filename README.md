# mirrordash-shl

**SHL**: a [MirrorDash](https://github.com/Menturan/MirrorDash) module for the Swedish Hockey League's table,
with your team's game live. Ported from MMM-SHL-Tabell.

![Game day: a countdown above the table, in the mirror's grey](screenshot.png)

- **The table:** rank, crest, team, +/- and points, lines under the playoff, play-in and play-out places. Your
  favourite team's row is lit. *Every Column* adds games, wins, overtime and goals.
- **The day before a game:** the favourite's game above the table, with a countdown where the score will be
  (*Ikväll 19:00*). Where the module may run scripts, the countdown ticks to the second.
- **During the game:** the game fills the card in place of the table: the score, the period and clock, and the
  goals and penalties as they happen. Five minutes after the final whistle the table is back.
- **Every game:** one line per game instead, while any are played.
- **When shl.se can't be reached:** the last table stays up. Once it is older than 90 minutes, the line under it
  says so.

## Looks

**Mirror grey** (the default) is white and greys like the rest of the mirror, crests included: the favourite and
live are carried by brightness. **Colour** is the original: the crests' colours, a gold favourite, red for live,
green and red goal difference and coloured zones.

## Settings

| Setting | Default | |
|---|---|---|
| Look | Mirror grey | Mirror grey or Colour |
| Favourite Team | FBK | A code or a name: FBK, Frölunda, LHF… Empty for none |
| Games Shown | The favourite's game | The favourite's, every game in progress, or none |
| Game Replaces the Table | on | The game fills the card while it is played |
| Goals and Penalties | on | For the favourite's game |
| Every Column | off | Games, wins, overtime, losses and goals |
| Crests | on | Fetched once, then served from the mirror |
| Teams Shown | 14 | Fewer for the top of the table |
| Show When Updated | on | *Senast uppdaterad 18:46*, and the warning |
| Pulsing Live Dot | on | See below |

Under *Advanced*: how long before the game the countdown appears (24 h), how long the final score stays (5 min),
the divider lines (6, 10, 13), zone marks on the rank numbers, when the table counts as old (90 min) and the
series id, for another league run by the same provider.

### The pulsing dot

The dot by *LIVE* pulses while a game is played: the card's only motion, and only then. It keeps the screen
redrawing for those hours. *Pulsing Live Dot* off makes it stand still.

## Data

From shl.se's own site API, the one their gameday widget uses. It needs no key, is undocumented and owes us
nothing, so the module looks only as often as the original did: every 30 minutes on a day without hockey, every
10 on a game day, every minute only around and during play. The mirror keeps the last good answer of each, so
the table survives a network hiccup or an empty answer from the API.

## Home Assistant

The favourite's place in the table, its points, and whether it is playing.

## Development

```bash
uv run --group dev pytest
uvx mirrordash-sdk validate
```
