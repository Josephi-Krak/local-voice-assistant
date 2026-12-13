from jarvis.core import plugin, Ctx


@plugin(triggers=[
    "explain the server", "tell them about the server", "show off the server",
    "how does the server work", "what's on the server", "explain the media server",
    "tell me about the server",
])
def explain_server(text: str, ctx: Ctx) -> str:
    return (
        "So the whole setup runs on a self-hosted Proxmox server. "
        "There's a dedicated media VM with a 916 gigabyte drive — movies, shows, anime, cartoons, all in separate libraries. "
        "Jellyfin handles playback, kind of like a private Netflix with a custom interface. "
        "Sonarr and Radarr automate downloads — you request something through Jellyseerr, they find it, grab it, and it lands in Jellyfin automatically. "
        "There's even scripts running every 15 minutes fixing stuck downloads so nothing just sits there."
    )


@plugin(triggers=["what's in the server", "what do you have", "what shows do you have", "what movies do you have"])
def server_content(text: str, ctx: Ctx) -> str:
    return (
        "Movies, live action shows, anime, and cartoons — all separate libraries. "
        "Anime includes stuff like Frieren, Jujutsu Kaisen, Vinland Saga and Bleach. "
        "Cartoons have Adventure Time, Avatar, Samurai Jack, Regular Show. "
        "And about 27 movies. Around 239 gigs free if you want to request something."
    )
