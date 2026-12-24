# Pictures, speech, music and videos

Each command offers to start a model if none is up. Results go in `~/ai-output`.

## Pictures

Start the model once:

```bash
ai start z-image
```

When it says it's ready, ask for as many as you like. Each takes a few seconds, and is saved in a folder for its model, in `~/ai-output`:

```bash
ai image "a red fox in snow"
ai image "a red fox asleep in snow" --count 4
ai image "a red fox in snow" --seed 7 --num_inference_steps 20
```

Without `--model`, it goes to the picture model that's running, or else the usual one. Speech and video
work the same way. An agent uses the text model that's running, if there is one, but has no usual one.

`ai help z-image` lists what else that model can be told, and how to get the best from it. Each file also
holds its prompt, model, seed, size and settings, so you can make it again.

To save them somewhere else every time, put this in `~/.config/ai/config.toml`. For just one, add
`--out <folder>`.

```toml
output = "~/Pictures/ai"
```

When you're finished, `ai stop`.

To change a picture you have, say what should be different:

```bash
ai image "make the jacket red" --from me.png
ai image "an oil painting of a harbour" --from photo.jpg --how redraw --strength 0.8
```

`--from last` is the last picture you made. The first changes only what you ask, with `qwen-image-edit`. That
needs a bigger machine, so if another model is up, it asks before replacing it. The second draws the whole
picture again with `z-image-turbo`, keeping the rough layout: a higher `strength`, up to 1, keeps less, and
0.6 barely changes it.

## Speech

```bash
ai speech "Good morning. The kettle is on."
ai speech "All hands on deck!" --voice "an old sailor, gruff and slow"
ai speech --file story.txt --like ~/ai-output/voxcpm2/all-hands-on-deck-7.wav
```

It offers to rent a machine if one isn't running. `--voice` describes a voice, and gives a slightly
different one each time. When you like one, keep using it by giving its file to `--like`. The files
go in `~/ai-output` and hold what made them, as with pictures.

## Music

```bash
ai music "slow jazz piano with brushed drums, a rainy evening"
ai music "upbeat synthwave, female voice" --lyrics song.txt --seconds 120
```

Name the style, instruments, mood and voice. Lyrics go in a text file, where lines like `[verse]` and `[chorus]`
say what each part is. Without them, it's an instrumental.

## Videos

```bash
ai video "a red fox running through deep snow, seen from the side"
ai video "the fox looks up and trots away" --from ~/ai-output/z-image-turbo/a-red-fox-in-snow-7.png
ai video "a lighthouse in a storm" --size 704x1280 --seconds 3
```

They're up to 5 seconds long, without sound. These use `wan2.2-5b`, which takes about 5 minutes for each.
`--model wan2.2-14b` is better but takes most of an hour (about $1.75), and can't start from a picture. With
`--from`, the video takes the picture's shape. A shorter or smaller one is quicker, so it's a cheap way to try an idea. Say what
moves, and how the camera moves, not only what's there.

Some video models only understand a detailed scene plan. Give one a `prompt.writer` in its `model.toml`, and that text
model turns your sentence into the plan first.

`--lora` uses a style or a way of moving that you taught `wan2.2-5b`: see [LoRAs](loras.md).

## Write down what's said

```bash
ai transcribe meeting.mp3 > meeting.txt
ai transcribe holiday.mp4 --subtitles > holiday.srt
```

This runs on this computer, without a GPU: nothing is sent anywhere or rented. It offers to start the
model, which takes a few minutes the first time. After that, it takes about half as long as the recording
plays, and at least 20 seconds. `--language en` saves it working out the language. Only one model runs on
this computer at a time, so starting this stops another one. `ai stop` stops it.
