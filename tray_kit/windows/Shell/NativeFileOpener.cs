using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Security;
using Microsoft.Win32.SafeHandles;
using TrayKit.Core;

namespace TrayKit.Shell;

/// <summary>
/// Opens local files on Windows without following symbolic links or reparse points, validating
/// file type and attributes on the open handle to eliminate path-based TOCTOU races.
/// </summary>
internal static class NativeFileOpener
{
    private const long MaxFileBytes = 1024 * 1024;
    private const uint GenericRead = 0x80000000;
    private const uint FileShareAll = 0x00000001 | 0x00000002 | 0x00000004;
    private const uint OpenExisting = 3;
    private const uint FileFlagOpenReparsePoint = 0x00200000;
    private const uint FileTypeDisk = 1;
    private const uint FileAttributeDirectory = 0x00000010;
    private const uint FileAttributeDevice = 0x00000040;
    private const uint FileAttributeReparsePoint = 0x00000400;

    /// <summary>
    /// Opens <paramref name="path"/> without following reparse points and collects handle-bound
    /// <see cref="FileFacts"/> using the default 1 MiB size limit.
    /// </summary>
    /// <param name="path">Absolute local path to open.</param>
    /// <returns>An <see cref="OpenedFile"/> owning the open stream when valid, or facts-only on refusal.</returns>
    public static OpenedFile OpenForRead(string? path) => OpenForRead(path, MaxFileBytes);

    /// <summary>
    /// Opens <paramref name="path"/> without following reparse points and collects handle-bound
    /// <see cref="FileFacts"/>, refusing files larger than <paramref name="maxFileBytes"/>.
    /// </summary>
    /// <param name="path">Absolute local path to open.</param>
    /// <param name="maxFileBytes">Maximum permitted file size in bytes.</param>
    /// <returns>An <see cref="OpenedFile"/> owning the open stream when valid, or facts-only on refusal.</returns>
    public static OpenedFile OpenForRead(string? path, long maxFileBytes)
    {
        if (string.IsNullOrWhiteSpace(path) || maxFileBytes < 0)
        {
            return Missing();
        }

        SafeFileHandle? handle = null;
        try
        {
            handle = NativeMethods.CreateFileW(
                path,
                GenericRead,
                FileShareAll,
                IntPtr.Zero,
                OpenExisting,
                FileFlagOpenReparsePoint,
                IntPtr.Zero);

            if (handle.IsInvalid)
            {
                return Missing();
            }

            if (!NativeMethods.GetFileInformationByHandle(handle, out ByHandleFileInformation info))
            {
                return Missing();
            }

            bool isReparse = (info.FileAttributes & FileAttributeReparsePoint) != 0;
            bool isDirOrDevice = (info.FileAttributes & (FileAttributeDirectory | FileAttributeDevice)) != 0;
            bool isDisk = NativeMethods.GetFileType(handle) == FileTypeDisk;
            bool isRegular = isDisk && !isDirOrDevice;
            long length = ((long)info.FileSizeHigh << 32) | info.FileSizeLow;
            FileFacts facts = new FileFacts(true, isRegular, isReparse, length);

            if (!isRegular || isReparse || length < 0 || length > maxFileBytes)
            {
                return new OpenedFile(facts, null);
            }

            FileStream stream = new FileStream(handle, FileAccess.Read);
            handle = null;
            return new OpenedFile(facts, stream);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or ArgumentException or NotSupportedException or SecurityException)
        {
            return Missing();
        }
        finally
        {
            handle?.Dispose();
        }
    }

    /// <summary>
    /// Returns <see langword="true"/> when <paramref name="path"/> exists as a regular, non-reparse
    /// local disk file.
    /// </summary>
    /// <param name="path">The path to verify.</param>
    /// <returns><see langword="true"/> when <paramref name="path"/> is a regular local file.</returns>
    public static bool IsRegularLocalFile(string? path)
    {
        using OpenedFile opened = OpenForRead(path);
        return opened.Facts.Exists && opened.Facts.IsRegularFile && !opened.Facts.IsReparsePoint;
    }

    /// <summary>
    /// Returns <see langword="true"/> when <paramref name="path"/> or any existing ancestor directory
    /// is a Windows reparse point (symbolic link or junction).
    /// </summary>
    /// <param name="path">Directory path to inspect.</param>
    /// <returns><see langword="true"/> when a reparse point is present along <paramref name="path"/>.</returns>
    public static bool HasReparsePointInPath(string path)
    {
        try
        {
            string? current = Path.GetFullPath(path);
            while (!string.IsNullOrEmpty(current))
            {
                if (Directory.Exists(current) || File.Exists(current))
                {
                    FileAttributes attributes = File.GetAttributes(current);
                    if ((attributes & FileAttributes.ReparsePoint) != 0)
                    {
                        return true;
                    }
                }

                string? parent = Path.GetDirectoryName(current);
                if (string.Equals(parent, current, StringComparison.OrdinalIgnoreCase))
                {
                    break;
                }

                current = parent;
            }

            return false;
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or ArgumentException or NotSupportedException or SecurityException)
        {
            return true;
        }
    }

    private static OpenedFile Missing() => new OpenedFile(new FileFacts(false, false, false, 0), null);

    [StructLayout(LayoutKind.Sequential)]
    private struct FileTime
    {
        public uint LowDateTime;
        public uint HighDateTime;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct ByHandleFileInformation
    {
        public uint FileAttributes;
        public FileTime CreationTime;
        public FileTime LastAccessTime;
        public FileTime LastWriteTime;
        public uint VolumeSerialNumber;
        public uint FileSizeHigh;
        public uint FileSizeLow;
        public uint NumberOfLinks;
        public uint FileIndexHigh;
        public uint FileIndexLow;
    }

    /// <summary>
    /// Holds handle-verified <see cref="FileFacts"/> and an optional open <see cref="FileStream"/>.
    /// </summary>
    internal sealed class OpenedFile : IDisposable
    {
        /// <summary>
        /// Initializes a new instance of the <see cref="OpenedFile"/> class.
        /// </summary>
        /// <param name="facts">Handle-verified file facts.</param>
        /// <param name="stream">Open read-only stream, or <see langword="null"/> if refused or missing.</param>
        public OpenedFile(FileFacts facts, FileStream? stream)
        {
            Facts = facts;
            Stream = stream;
        }

        /// <summary>
        /// Gets the handle-verified file facts.
        /// </summary>
        public FileFacts Facts { get; }

        /// <summary>
        /// Gets the open read-only stream, or <see langword="null"/> when the file was missing or refused.
        /// </summary>
        public FileStream? Stream { get; }

        /// <inheritdoc />
        public void Dispose()
        {
            Stream?.Dispose();
        }
    }

    private static class NativeMethods
    {
        [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode, ExactSpelling = true)]
        [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
        internal static extern SafeFileHandle CreateFileW(
            string lpFileName,
            uint dwDesiredAccess,
            uint dwShareMode,
            IntPtr lpSecurityAttributes,
            uint dwCreationDisposition,
            uint dwFlagsAndAttributes,
            IntPtr hTemplateFile);

        [DllImport("kernel32.dll", SetLastError = true, ExactSpelling = true)]
        [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
        internal static extern uint GetFileType(SafeFileHandle hFile);

        [DllImport("kernel32.dll", SetLastError = true, ExactSpelling = true)]
        [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
        [return: MarshalAs(UnmanagedType.Bool)]
        internal static extern bool GetFileInformationByHandle(
            SafeFileHandle hFile,
            out ByHandleFileInformation lpFileInformation);
    }
}
