# YouTube publishing and quota operations

## Google Cloud setup

1. Create or select a Google Cloud project owned by the channel operator.
2. Enable **YouTube Data API v3** and **YouTube Analytics API**.
3. Create an OAuth 2.0 Desktop application client. Complete consent and authorize the Google account that owns or manages the target channel.
4. The bootstrap requests:
   - `https://www.googleapis.com/auth/youtube.force-ssl` for uploads and playlist creation/insertion.
   - `https://www.googleapis.com/auth/yt-analytics.readonly` for analytics feedback.
5. If a refresh token was previously issued with the narrower `youtube.upload` scope, run the OAuth bootstrap again and grant the expanded scope. Replace the server-side refresh token securely; never commit it.

The authenticated Google account determines the channel. Verify the intended channel in YouTube Studio before enabling publication.

## Default API quota considerations

Google currently documents a default allocation of 10,000 units/day for most YouTube Data API methods, plus separate daily buckets for search and video uploads. Quota resets at midnight Pacific Time.

| Operation | Quota cost |
|---|---:|
| Create playlist (`playlists.insert`) | 50 units |
| Add video to playlist (`playlistItems.insert`) | 50 units |
| List playlist items | 1 unit per request |
| Upload video (`videos.insert`) | Separate 100 uploads/day default bucket |

A playlist with 20 videos therefore costs approximately 1,050 units to create and populate, excluding later reads or other API calls. Monitor the project's Quotas page in Google Cloud Console. Invalid API requests also consume at least one quota unit.

## Playlist workflow

- The API accepts 1–50 content IDs and requires every release to already have a published YouTube video ID.
- Playlist privacy defaults to private; choose unlisted/public only when intended.
- Playlist item insertion checks current membership before writing. It also handles the API's `manualSortRequired` error by retrying without an explicit position.
- A network/5xx failure during playlist creation is marked `creation_unknown`; the engine does not blindly create another playlist.
  - If the playlist exists, verify it in YouTube Studio and call `POST /music/playlists/{id}/reconcile` with its ID.
  - If it does not exist, explicitly confirm that in YouTube Studio with `POST /music/playlists/{id}/confirm-not-created`, then call the retry endpoint.
- Partial item insertion can be retried safely because each video is checked against the remote playlist before another insert.
- Playlist creation is currently on demand through the authenticated API. No automatic playlist cadence is configured.

## Error handling

- `rateLimitExceeded` (403) is treated as transient and retried with the durable job backoff.
- `quotaExceeded` (403) is not retried in a tight loop. Check the quota dashboard and retry after the daily reset or an approved quota increase.
- `RATE_LIMIT_EXCEEDED` (429) when creating public/unlisted playlists is retryable.
- Never increase quota, change OAuth scopes, or enable public publishing without the channel owner's approval.

## Publication controls

The engine's review gate still requires owner-controlled rights, audience, synthetic-media and policy checks. OAuth permission only authorizes API operations; it does not grant copyright or commercial-use rights to anime/manga material, artwork, music or voices.
