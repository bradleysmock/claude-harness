from harness import Spec

spec = Spec(
    id="fallback-notify",
    description="Add notify(channels, recipient, message) that tries each Channel in order and stops at the first success.",
    constraints=[
        "Accept any notify.channels.Channel; catch only DeliveryError.",
        "Retry each channel with notify.retry.with_retries before moving on.",
    ],
    acceptance_criteria=[
        "Returns the name of the first channel whose send succeeds.",
        "Does not call later channels after a success.",
        "Raises DeliveryError listing every channel when all channels fail.",
        "Raises ValueError when the channel list is empty.",
    ],
    target_file="notify/fallback.py",
    reference_files=["notify/channels.py", "notify/retry.py"],
    language="python",
)
