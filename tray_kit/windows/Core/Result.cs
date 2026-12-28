namespace TrayKit.Core;

/// <summary>
/// Outcome of a fallible pure operation: either a <see cref="Value"/> or an <see cref="Error"/> reason.
/// </summary>
/// <typeparam name="T">The success payload type.</typeparam>
/// <param name="Value">The parsed value on success, or <see langword="null"/> on failure.</param>
/// <param name="Error">A short human-readable failure reason, or <see langword="null"/> on success.</param>
public sealed record Result<T>(T? Value, string? Error)
{
    /// <summary>
    /// Gets a value indicating whether the operation succeeded.
    /// </summary>
    public bool IsSuccess => Error is null;
}
