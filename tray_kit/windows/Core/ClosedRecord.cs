using System;
using System.Globalization;
using System.IO;
using System.Text;

namespace TrayKit.Core;

/// <summary>
/// The record <b>Quit</b> leaves so that a closed tray stays closed until its user next signs in: the
/// time of the current sign-in, as plain ASCII digits. Every doubt is settled toward showing the tray.
/// </summary>
public static class ClosedRecord
{
    /// <summary>
    /// The record's file name, in the folder that holds <c>settings.json</c>. The installer deletes
    /// the file by this name, so it is part of the tray contract.
    /// </summary>
    public const string FileName = "closed-until-sign-in.txt";

    /// <summary>
    /// Formats the record's whole content for a sign-in time.
    /// </summary>
    /// <param name="signInTime">When the user signed in, as Windows reports it for the session.</param>
    /// <returns>The time as invariant digits, without a trailing newline.</returns>
    public static string Format(long signInTime) => signInTime.ToString(CultureInfo.InvariantCulture);

    /// <summary>
    /// Decides whether a record keeps the tray closed, which only an exact record of the current
    /// sign-in does.
    /// </summary>
    /// <param name="content">Readable stream positioned at the start of the record.</param>
    /// <param name="length">Reported length of the record in bytes.</param>
    /// <param name="signInTime">The current sign-in time, or <see langword="null"/> when unknown.</param>
    /// <returns><see langword="true"/> when the record was written during the current sign-in.</returns>
    public static bool KeepsClosed(Stream content, long length, long? signInTime)
    {
        ArgumentNullException.ThrowIfNull(content);

        if (signInTime is not > 0)
        {
            return false;
        }

        // Comparing with the only valid content rejects a sign, a space, a leading zero, or any other
        // malformed record without parsing it, and bounds the read by a valid record's size.
        byte[] expected = Encoding.ASCII.GetBytes(Format(signInTime.Value));
        if (length != expected.Length)
        {
            return false;
        }

        // One spare byte exposes a file that grew after its length was reported.
        byte[] actual = new byte[expected.Length + 1];
        try
        {
            int read = content.ReadAtLeast(actual, actual.Length, throwOnEndOfStream: false);
            return actual.AsSpan(0, read).SequenceEqual(expected);
        }
        catch (IOException)
        {
            return false;
        }
    }
}
