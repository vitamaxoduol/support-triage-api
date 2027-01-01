# Demo video script

Target: 90 seconds. The command below shows one scene at a time; press **Enter** to move on.
It makes no Gemini calls. It shows real Gemini answers that were saved earlier, so every take
is the same. All customers and messages are fictional.

```bash
python -m support_triage.demo_video
```

| Time | Scene | Say |
|---|---|---|
| 0:00 | Title | Hi, I'm [your name]. My background is in Population Health, backend engineering and site reliability. I built this prototype to help a cash-assistance help desk in Kenya send each message to the right team, and to stay safe when the AI gets it wrong. |
| 0:12 | 1. Conversation | This customer mixes Kiswahili and English: their payment hasn't arrived. Later they only write, "Any update?" The system reads the whole conversation, so it still knows this is about the missing payment. |
| 0:27 | 2. A safety risk | This customer thinks someone else is using their account. The phone number is hidden before the AI sees it. While labelling test messages, I noticed that cases like this weren't sent for review. Now they are. |
| 0:42 | 3. Policy reply | It can also suggest a reply in Kiswahili, based on the help desk's policy. Code checks that the quote is exact, and nothing is sent automatically. |
| 0:54 | 4. Correction | The AI also makes mistakes. Here, "Any update?" is all the customer wrote, and the AI guessed it was about a payment. The system asked for a review, and a person corrected it. |
| 1:07 | 5. Results | On 84 held-out messages, Gemini chose the right team for 80. But AI wrote those messages, so real ones will be harder. |
| 1:18 | Stay on 5 | Next, I want to test it with other fluent speakers and real help-desk staff, so that people get help in the language they actually use. |

## Before recording

1. Run `docker compose up -d --wait db`, then run the command once to check every scene.
2. Use a large terminal font, about 20 pt, in a window about 85 characters wide.
3. Close other windows and turn off notifications. Never show `.env` or another terminal.
4. Practise twice with a timer. If you run over 90 seconds, shorten scene 3.

## While recording

- Start recording with the title on screen. Press Enter, pause for a second, then speak.
- If you make a mistake, stop and start again. The screens will be the same.
- Ubuntu's built-in recorder (**Ctrl+Shift+Alt+R**) does not record your microphone. Use OBS
  Studio, or another recorder that captures the screen and your voice.

## Before sharing

- Watch it once with sound. Check that the text is readable on a phone.
- Check that no token, key, email address or real customer detail is visible.
- Open the video link in a private window to confirm that it works without signing in.
- Add captions if you can, with the Kiswahili messages translated.
