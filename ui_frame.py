import discord


def make_frame(
    title: str,
    description: str = "",
    footer: str = "",
    color: discord.Color | None = None,
    thumbnail_url: str | None = None,
    image_url: str | None = None,
) -> discord.Embed:
    embed_color = color or discord.Color.from_rgb(138, 43, 226)
    embed = discord.Embed(
        title=title,
        description=description,
        color=embed_color,
    )
    if thumbnail_url:
        embed.set_thumbnail(url=thumbnail_url)
    if image_url:
        embed.set_image(url=image_url)
    if footer:
        embed.set_footer(text=footer)
    return embed