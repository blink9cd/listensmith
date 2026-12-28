using System;
using Xunit;

namespace TrayKit.Core.Tests;

public sealed class PageLinkDecisionTests
{
    [Fact]
    public void Decide_opens_http_and_https_externally()
    {
        Uri current = new Uri("file:///C:/Example/pages/status.html");

        Assert.Equal(
            LinkAction.OpenExternal,
            PageLinkDecision.Decide(new Uri("https://example.com/docs"), current, "C:\\Example\\pages"));
        Assert.Equal(
            LinkAction.OpenExternal,
            PageLinkDecision.Decide(new Uri("http://example.com/docs"), current, "C:\\Example\\pages"));
    }

    [Fact]
    public void Decide_cancels_javascript_mailto_and_relative_uris()
    {
        Uri current = new Uri("file:///C:/Example/pages/status.html");

        Assert.Equal(
            LinkAction.Cancel,
            PageLinkDecision.Decide(new Uri("javascript:alert(1)"), current, "C:\\Example\\pages"));
        Assert.Equal(
            LinkAction.Cancel,
            PageLinkDecision.Decide(new Uri("mailto:test@example.com"), current, "C:\\Example\\pages"));
        Assert.Equal(
            LinkAction.Cancel,
            PageLinkDecision.Decide(new Uri("relative/page.html", UriKind.Relative), current, "C:\\Example\\pages"));
    }

    [Fact]
    public void Decide_allows_same_file_fragment_in_place_even_outside_root()
    {
        Uri current = new Uri("file:///C:/Example/other/status.html");
        Uri target = new Uri("file:///C:/Example/other/status.html#section-2");

        Assert.Equal(
            LinkAction.InPlace,
            PageLinkDecision.Decide(target, current, "C:\\Example\\pages"));
    }

    [Fact]
    public void Decide_allows_html_inside_root_in_place_and_reloads_outside_root()
    {
        Uri current = new Uri("file:///C:/Example/pages/status.html");

        Assert.Equal(
            LinkAction.InPlace,
            PageLinkDecision.Decide(new Uri("file:///C:/Example/pages/sub/findings.htm"), current, "C:\\Example\\pages"));
        Assert.Equal(
            LinkAction.InPlace,
            PageLinkDecision.Decide(new Uri("file:///tmp/pages/next.html"), new Uri("file:///tmp/pages/index.html"), "/tmp/pages/"));
        Assert.Equal(
            LinkAction.ReloadWithAccess,
            PageLinkDecision.Decide(new Uri("file:///C:/Example/elsewhere/report.html"), current, "C:\\Example\\pages"));
        Assert.Equal(
            LinkAction.ReloadWithAccess,
            PageLinkDecision.Decide(new Uri("file:///C:/Example/pages_sibling/report.html"), current, "C:\\Example\\pages"));
    }

    [Fact]
    public void Decide_opens_passive_local_non_html_files_externally_and_cancels_executables()
    {
        Uri current = new Uri("file:///C:/Example/pages/status.html");

        Assert.Equal(
            LinkAction.OpenExternal,
            PageLinkDecision.Decide(new Uri("file:///C:/Example/pages/run.log"), current, "C:\\Example\\pages"));
        Assert.Equal(
            LinkAction.OpenExternal,
            PageLinkDecision.Decide(new Uri("file:///C:/Example/pages/notes.md"), current, "C:\\Example\\pages"));
        Assert.Equal(
            LinkAction.OpenExternal,
            PageLinkDecision.Decide(new Uri("file:///C:/Example/pages/report.pdf"), current, "C:\\Example\\pages"));

        Assert.Equal(
            LinkAction.Cancel,
            PageLinkDecision.Decide(new Uri("file:///C:/Example/pages/run.exe"), current, "C:\\Example\\pages"));
        Assert.Equal(
            LinkAction.Cancel,
            PageLinkDecision.Decide(new Uri("file:///C:/Example/pages/script.bat"), current, "C:\\Example\\pages"));
        Assert.Equal(
            LinkAction.Cancel,
            PageLinkDecision.Decide(new Uri("file:///C:/Example/pages/script.ps1"), current, "C:\\Example\\pages"));
        Assert.Equal(
            LinkAction.Cancel,
            PageLinkDecision.Decide(new Uri("file:///C:/Example/pages/shortcut.lnk"), current, "C:\\Example\\pages"));
        Assert.Equal(
            LinkAction.Cancel,
            PageLinkDecision.Decide(new Uri("file:///C:/Example/pages/noext"), current, "C:\\Example\\pages"));
    }

    [Fact]
    public void Decide_rejects_unc_hosts_relative_current_traversal_and_empty_root()
    {
        Uri current = new Uri("file:///C:/Example/pages/status.html");

        Assert.Equal(
            LinkAction.Cancel,
            PageLinkDecision.Decide(new Uri("file://evil.example/share/status.html"), current, "C:\\Example\\pages"));
        Assert.Equal(
            LinkAction.Cancel,
            PageLinkDecision.Decide(new Uri("file://evil.example/share/notes.txt"), current, "C:\\Example\\pages"));
        Assert.Equal(
            LinkAction.Cancel,
            PageLinkDecision.Decide(new Uri("file:///C:/Example/pages/next.html"), new Uri("relative.html", UriKind.Relative), "C:\\Example\\pages"));
        Assert.Equal(
            LinkAction.Cancel,
            PageLinkDecision.Decide(new Uri("file:///C:/Example/pages/next.html"), current, string.Empty));
        Assert.Equal(
            LinkAction.Cancel,
            PageLinkDecision.Decide(new Uri("file:///C:/Example/pages/next.html"), current, "   "));
        Assert.Equal(
            LinkAction.ReloadWithAccess,
            PageLinkDecision.Decide(new Uri("file:///C:/Example/pages/%2e%2e/secret/page.html"), current, "C:\\Example\\pages"));
        Assert.Equal(
            LinkAction.ReloadWithAccess,
            PageLinkDecision.Decide(new Uri("file:///C:/Example/pages/..%5csecret/page.html"), current, "C:\\Example\\pages"));
        Assert.Equal(
            LinkAction.InPlace,
            PageLinkDecision.Decide(new Uri("file:///C:/Example/pages/status.html"), new Uri("https://example.com/"), "C:\\Example\\pages\\.\\sub\\.."));
        Assert.Equal(
            LinkAction.InPlace,
            PageLinkDecision.Decide(new Uri("file:///C:/Example/pages/status.html"), current, "C:\\..\\..\\Example\\pages"));
        Assert.Equal(
            LinkAction.InPlace,
            PageLinkDecision.Decide(new Uri("file:///tmp/status.html"), new Uri("file:///tmp/index.html"), "/"));
    }

    [Fact]
    public void IsUnderAnyRoot_and_IsLocalHtmlFile_enforce_configured_roots_and_extensions()
    {
        string[] roots = [string.Empty, "C:\\Example\\pages", "C:\\Example\\reports"];

        Assert.True(PageLinkDecision.IsUnderAnyRoot(new Uri("file:///C:/Example/pages/sub/status.html"), roots));
        Assert.True(PageLinkDecision.IsUnderAnyRoot(new Uri("file:///C:/Example/reports/summary.htm"), roots));
        Assert.False(PageLinkDecision.IsUnderAnyRoot(new Uri("file:///C:/Example/pages/%2e%2e/secret/status.html"), roots));
        Assert.False(PageLinkDecision.IsUnderAnyRoot(new Uri("file:///C:/Example/other/status.html"), roots));
        Assert.False(PageLinkDecision.IsUnderAnyRoot(new Uri("file://server/share/status.html"), roots));
        Assert.False(PageLinkDecision.IsUnderAnyRoot(new Uri("https://example.com/status.html"), roots));

        Assert.True(PageLinkDecision.IsLocalHtmlFile("C:\\Example\\pages\\status.html"));
        Assert.True(PageLinkDecision.IsLocalHtmlFile("/tmp/pages/status.htm"));
        Assert.False(PageLinkDecision.IsLocalHtmlFile("C:\\Example\\pages\\run.exe"));
        Assert.False(PageLinkDecision.IsLocalHtmlFile("\\\\server\\share\\status.html"));
        Assert.False(PageLinkDecision.IsLocalHtmlFile(string.Empty));
    }
}
