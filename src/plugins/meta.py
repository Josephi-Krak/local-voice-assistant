from jarvis.core import plugin, all_plugins, Ctx


@plugin(triggers=["stop", "cancel", "never mind", "nevermind", "forget it", "that's all", "thats all"])
def cancel(text: str, ctx: Ctx) -> str:
    return "Understood."


@plugin(triggers=["what can you do", "help me", "list commands", "what do you know", "help"])
def help_cmd(text: str, ctx: Ctx) -> str:
    return (
        "I can control your music — play, pause, skip, go back. "
        "Adjust volume or toggle mute. "
        "Open apps like Discord, YouTube, or YouTube Music. "
        "I can explain the media server setup if you want to show someone. "
        "And if you just want to talk or ask something, I'll do my best."
    )
