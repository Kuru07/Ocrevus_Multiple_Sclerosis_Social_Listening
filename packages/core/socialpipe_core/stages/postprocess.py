from socialpipe_ports.models import Post
from socialpipe_ports.routing import Router


def run_postprocess(posts: list[Post], router: Router) -> list[Post]:
    """Apply Entity Bucket routing to every post in the batch."""
    updated: list[Post] = []
    for post in posts:
        updated.append(router.apply(post))
    return updated
