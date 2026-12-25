# The menu

`ai`, by itself, opens a menu. It can do most things, and the other pages have the same ones as commands.

```bash
ai
```

This is the easiest way in: you don't need to know any names or commands. The arrow keys move, Enter chooses,
Esc goes back and `q` leaves. It begins with what's running, and what that has cost:

```
z-image is up: $0.42 so far ($1.86 an hour)

> Continue with z-image
  Make something else             picture, speech, music, video
  Chat or code, in this folder    ai opencode
  Stop z-image                    ai stop
  Back something up               ai backup
  Check backups                   ai backups
  Help                            ai help
```

The first choice never costs or deletes anything by itself. The words on the right are the same thing as a command.

**To code or chat**, go to your project's folder first, and choose that. Then choose a model:

```
Which model?

  glm-5     bedrock          $1.00 in, $3.20 out/mil   ready now      the best value for short tasks
> kimi      bedrock          $4.40 in, $22.00 out/mil  ready now      the most powerful, and the dearest
  gpt-oss   this computer                              free, slow     the weakest: for testing
  qwen-big  rented (AWS)     $2.24 an hour             5-20 min wait  the most powerful that you can run yourself
  qwen-big  rented (Runpod)  $1.12 an hour             5-20 min wait  the most powerful that you can run yourself
```

Each row is a model in one place, so one that runs in two has two rows. Then comes what it costs, and how soon
it's ready. `/mil` is per million tokens, and a session of those stops at a limit. A rented machine is paid for
by the hour, and it asks before renting one. In a narrow window, what doesn't fit is shown under the list for the
row you're on. OpenCode then opens in this folder.

**To make a picture**, choose *Make something*, *Picture*, then `z-image`. When it's ready, say what you want:

```
• What should it show?  (/options for more)
> a red fox in snow
```

It saves the picture in `~/ai-output`, says where, how long it took and what the rented machine has cost so far.
Then it asks for the next one. `/options` lists what else this model can do, such as:

```
  /again                 Make the last one again, a little different
  /redraw                Redraw one in another style
  /size                  width x height. Without it, 1024x1024 or the shape of --from
  /num_inference_steps   how many times it goes over the picture (usually 9)
  /lora                  Use a LoRA
  /set                   Any other setting of the model, as <name>=<value>
  /quit                  Leave, and choose whether to stop the model
```

You can also type those, with what you want: `/redraw an oil painting`, `/size 1280x720`. From there, each request starts from the
last result, and `/undo` goes back one. `/stop` leaves and stops the model at once.

**To copy a voice, sing your lyrics, or start from a picture you have**, choose that in `/options`. It offers the
last ones you made, or you can type where a file is, such as `~/Music/me.wav`. In Windows,
`C:\Users\me\photo.png` is `/mnt/c/Users/me/photo.png` here.

**To teach a model something new**, choose that at the start. It asks for a folder of pictures: see
[how to prepare one](loras.md#train-one). If you leave while it's training, the menu begins with a way back to it.

**To keep a copy of a model or a LoRA**, choose *Back something up*, then what, then where. It says how big it is
and what that costs, and asks. See [Backups](backups.md).

**To change to another model**, make something else with it. Only one can be up at a time, so it asks before
replacing the one you have.
