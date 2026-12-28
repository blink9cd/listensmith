using System;
using System.Collections.Generic;
using System.Globalization;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Shapes;
using TrayKit.Core;

namespace TrayKit.Shell;

/// <summary>
/// Populates the tray's <see cref="ContextMenu"/> from evaluated state, acknowledgments,
/// pages, declarative actions, settings submenu, and footer controls.
/// </summary>
internal static class TrayMenuBuilder
{
    private const int MaxMenuTextLength = 200;

    /// <summary>
    /// Clears and rebuilds <paramref name="menu"/> using <paramref name="state"/> and <paramref name="callbacks"/>.
    /// </summary>
    /// <param name="menu">The tray context menu to populate.</param>
    /// <param name="state">Immutable snapshot of menu data to render.</param>
    /// <param name="callbacks">Handlers wired to interactive menu items.</param>
    public static void Populate(ContextMenu menu, State state, Callbacks callbacks)
    {
        ArgumentNullException.ThrowIfNull(menu);
        ArgumentNullException.ThrowIfNull(state);
        ArgumentNullException.ThrowIfNull(callbacks);

        menu.Items.Clear();

        AddStatusLine(menu, state);
        AddProblemRows(menu, state, callbacks);
        AddPrimarySection(menu, state, callbacks);
        AddSettingsSubmenu(menu, state, callbacks);
        AddFooter(menu, state, callbacks);
    }

    /// <summary>
    /// Creates the colored status dot icon for a <see cref="Light"/>.
    /// </summary>
    /// <param name="light">The status light to render.</param>
    /// <returns>An <see cref="Ellipse"/> styled with the resource brush for <paramref name="light"/>.</returns>
    public static Ellipse CreateLightDot(Light light)
    {
        string brushKey = "LightBrush." + light.ToString();
        Brush brush = Application.Current.TryFindResource(brushKey) as Brush ?? Brushes.Gray;
        return new Ellipse
        {
            Width = 10,
            Height = 10,
            Fill = light == Light.Off ? Brushes.Transparent : brush,
            Stroke = brush,
            StrokeThickness = light == Light.Off ? 2 : 0,
        };
    }

    private static void AddStatusLine(ContextMenu menu, State state)
    {
        string statusText = DisplayTextSanitizer.Sanitize(
            MenuText.CapitalizeFirstLetter(BarSpeech.Words(state.Split.EffectiveSummary)),
            MaxMenuTextLength);
        menu.Items.Add(MenuText.CreateDisabledItem(statusText));
    }

    private static TrayAction? FindPrimaryPageApp(State state)
    {
        if (!state.ActionsEnabled)
        {
            return null;
        }

        foreach (TrayAction action in state.Actions)
        {
            if (action.Group == TrayActionGroup.Primary && action.Kind == TrayActionKind.PageApp)
            {
                return action;
            }
        }

        return null;
    }

    private static void AddProblemRows(ContextMenu menu, State state, Callbacks callbacks)
    {
        ProblemSplit split = state.Split;
        if (split.ActiveRows.Count == 0 && split.AcknowledgedRows.Count == 0)
        {
            return;
        }

        menu.Items.Add(new Separator());
        TrayAction? primaryPageApp = FindPrimaryPageApp(state);

        foreach (TrayRow row in split.ActiveRows)
        {
            AddActiveRow(menu, row, state.CanAcknowledge, primaryPageApp, callbacks);
        }

        if (state.CanAcknowledge && split.OffersAcknowledgeAll)
        {
            string label = string.Format(
                CultureInfo.InvariantCulture,
                "Acknowledge all ({0})",
                split.EffectiveSummary.Count);
            MenuItem ackAllItem = new MenuItem { Header = label };
            ackAllItem.Click += (_, _) => callbacks.OnAcknowledgeAll();
            menu.Items.Add(ackAllItem);
        }

        if (split.AcknowledgedRows.Count > 0)
        {
            AddAcknowledgedSubmenu(menu, split.AcknowledgedRows, callbacks);
        }
    }

    private static void AddActiveRow(
        ContextMenu menu,
        TrayRow row,
        bool canAcknowledge,
        TrayAction? primaryPageApp,
        Callbacks callbacks)
    {
        string safeRowText = DisplayTextSanitizer.Sanitize(row.Text, MaxMenuTextLength);
        MenuItem rowItem = MenuText.CreateItem(safeRowText);
        if (row.Light is Light light)
        {
            rowItem.Icon = CreateLightDot(light);
        }

        bool canAckRow = canAcknowledge
            && row.Counted
            && row.Light is Light problemLight
            && problemLight is not (Light.Good or Light.Off);

        if (row.Light == Light.Finding)
        {
            if (primaryPageApp is not null)
            {
                TrayAction capturedPageApp = primaryPageApp;
                MenuItem openTriageItem = MenuText.CreateItem(
                    DisplayTextSanitizer.Sanitize(capturedPageApp.Name, MaxMenuTextLength));
                openTriageItem.Click += (_, _) => callbacks.OnOpenPageApp(capturedPageApp);
                rowItem.Items.Add(openTriageItem);

                if (canAckRow)
                {
                    TrayRow captured = row;
                    MenuItem muteItem = new MenuItem { Header = "Mute until new findings" };
                    muteItem.Click += (_, _) => callbacks.OnAcknowledge(captured);
                    rowItem.Items.Add(muteItem);
                }
            }
            else if (canAckRow)
            {
                TrayRow captured = row;
                MenuItem ackItem = new MenuItem { Header = "Acknowledge" };
                ackItem.Click += (_, _) => callbacks.OnAcknowledge(captured);
                rowItem.Items.Add(ackItem);
            }
            else
            {
                rowItem.IsEnabled = false;
            }
        }
        else if (canAckRow)
        {
            TrayRow captured = row;
            MenuItem ackItem = new MenuItem { Header = "Acknowledge" };
            ackItem.Click += (_, _) => callbacks.OnAcknowledge(captured);
            rowItem.Items.Add(ackItem);
        }
        else
        {
            rowItem.IsEnabled = false;
        }

        menu.Items.Add(rowItem);
    }

    private static void AddAcknowledgedSubmenu(
        ContextMenu menu,
        IReadOnlyList<TrayRow> acknowledgedRows,
        Callbacks callbacks)
    {
        string header = string.Format(
            CultureInfo.InvariantCulture,
            "Acknowledged ({0})",
            acknowledgedRows.Count);
        MenuItem group = new MenuItem { Header = header };

        foreach (TrayRow row in acknowledgedRows)
        {
            string safeRowText = DisplayTextSanitizer.Sanitize(row.Text, MaxMenuTextLength);
            string steadyKey = CauseSteady.Normalize(row.Text);
            MenuItem rowItem = MenuText.CreateItem(safeRowText);
            if (row.Light is Light light)
            {
                rowItem.Icon = CreateLightDot(light);
            }

            MenuItem undoItem = new MenuItem { Header = "Undo" };
            undoItem.Click += (_, _) => callbacks.OnUndo(steadyKey);
            rowItem.Items.Add(undoItem);
            group.Items.Add(rowItem);
        }

        group.Items.Add(new Separator());
        MenuItem undoAllItem = new MenuItem { Header = "Undo all" };
        undoAllItem.Click += (_, _) => callbacks.OnUndoAll();
        group.Items.Add(undoAllItem);

        menu.Items.Add(group);
    }

    private static void AddPrimarySection(ContextMenu menu, State state, Callbacks callbacks)
    {
        if (!state.ActionsEnabled)
        {
            return;
        }

        bool hasPrimary = state.Pages.Count > 0;
        if (!hasPrimary)
        {
            for (int i = 0; i < state.Actions.Count; i++)
            {
                if (state.Actions[i].Group == TrayActionGroup.Primary)
                {
                    hasPrimary = true;
                    break;
                }
            }
        }

        if (!hasPrimary)
        {
            return;
        }

        menu.Items.Add(new Separator());

        for (int i = 0; i < state.Actions.Count; i++)
        {
            TrayAction action = state.Actions[i];
            if (action.Group == TrayActionGroup.Primary && action.Kind == TrayActionKind.PageApp)
            {
                AddActionItem(menu.Items, i, action, state, callbacks);
            }
        }

        foreach (TrayPage page in state.Pages)
        {
            TrayPage captured = page;
            string safePageName = DisplayTextSanitizer.Sanitize(captured.Name, MaxMenuTextLength);
            MenuItem pageItem = MenuText.CreateItem(safePageName);
            pageItem.Click += (_, _) => callbacks.OnOpenPage(captured);
            menu.Items.Add(pageItem);
        }

        for (int i = 0; i < state.Actions.Count; i++)
        {
            TrayAction action = state.Actions[i];
            if (action.Group == TrayActionGroup.Primary && action.Kind != TrayActionKind.PageApp)
            {
                AddActionItem(menu.Items, i, action, state, callbacks);
            }
        }
    }

    private static void AddSettingsSubmenu(ContextMenu menu, State state, Callbacks callbacks)
    {
        menu.Items.Add(new Separator());
        MenuItem settingsMenu = new MenuItem { Header = "Settings" };

        bool hasSettingsActions = false;
        if (state.ActionsEnabled)
        {
            for (int i = 0; i < state.Actions.Count; i++)
            {
                TrayAction action = state.Actions[i];
                if (action.Group == TrayActionGroup.Settings)
                {
                    AddActionItem(settingsMenu.Items, i, action, state, callbacks);
                    hasSettingsActions = true;
                }
            }
        }

        if (hasSettingsActions)
        {
            settingsMenu.Items.Add(new Separator());
        }

        MenuItem loginItem = new MenuItem
        {
            Header = "Start at login",
            IsCheckable = true,
            IsChecked = state.ActionsEnabled && state.LoginEnabled,
            IsEnabled = state.ActionsEnabled && !state.LoginToggleBusy,
        };
        loginItem.Click += (_, _) => callbacks.OnLoginToggle(loginItem);
        settingsMenu.Items.Add(loginItem);

        menu.Items.Add(settingsMenu);
    }

    private static void AddActionItem(
        ItemCollection target,
        int index,
        TrayAction action,
        State state,
        Callbacks callbacks)
    {
        int capturedIndex = index;
        TrayAction capturedAction = action;

        if (capturedAction.Kind == TrayActionKind.Command)
        {
            if (state.ActionController.IsRunning(index))
            {
                string busySource = string.IsNullOrWhiteSpace(capturedAction.BusyLabel)
                    ? capturedAction.Name
                    : capturedAction.BusyLabel;
                MenuItem busyItem = MenuText.CreateItem(DisplayTextSanitizer.Sanitize(busySource, MaxMenuTextLength));
                busyItem.IsEnabled = false;
                target.Add(busyItem);
            }
            else
            {
                MenuItem runItem = MenuText.CreateItem(DisplayTextSanitizer.Sanitize(capturedAction.Name, MaxMenuTextLength));
                if (state.ReadCheckState(capturedAction) is bool isChecked)
                {
                    runItem.IsCheckable = true;
                    runItem.IsChecked = isChecked;
                }

                runItem.Click += (_, _) => callbacks.OnRunAction(capturedIndex, capturedAction);
                target.Add(runItem);
            }
        }
        else if (capturedAction.Kind == TrayActionKind.PageApp)
        {
            MenuItem pageAppItem = MenuText.CreateItem(DisplayTextSanitizer.Sanitize(capturedAction.Name, MaxMenuTextLength));
            pageAppItem.Click += (_, _) => callbacks.OnOpenPageApp(capturedAction);
            target.Add(pageAppItem);
        }
        else
        {
            MenuItem openItem = MenuText.CreateItem(DisplayTextSanitizer.Sanitize(capturedAction.Name, MaxMenuTextLength));
            openItem.Click += (_, _) => callbacks.OnOpenAction(capturedIndex, capturedAction);
            target.Add(openItem);
        }

        if (state.ActionController.GetError(index) is string error)
        {
            string safeError = DisplayTextSanitizer.Sanitize(error, MaxMenuTextLength);
            MenuItem errorItem = MenuText.CreateItem("  " + safeError);
            errorItem.IsEnabled = false;
            target.Add(errorItem);
        }
    }

    private static void AddFooter(ContextMenu menu, State state, Callbacks callbacks)
    {
        menu.Items.Add(new Separator());

        string safeName = DisplayTextSanitizer.Sanitize(state.DisplayName, MaxMenuTextLength);
        MenuItem aboutItem = MenuText.CreateItem("About " + safeName);
        aboutItem.Click += (_, _) => callbacks.OnShowAbout();
        menu.Items.Add(aboutItem);

        MenuItem quitItem = new MenuItem { Header = "Quit" };
        quitItem.Click += (_, _) => callbacks.OnQuit();
        menu.Items.Add(quitItem);
    }

    /// <summary>
    /// Snapshot of all display state needed to populate the tray menu.
    /// </summary>
    /// <param name="DisplayName">Tool display name.</param>
    /// <param name="Split">Evaluated problem split between active and acknowledged rows.</param>
    /// <param name="CanAcknowledge">Whether rows may be acknowledged in this render.</param>
    /// <param name="ActionsEnabled">Whether pages, actions, and login toggle are interactive.</param>
    /// <param name="Pages">Configured status pages.</param>
    /// <param name="Actions">Configured declarative actions.</param>
    /// <param name="ActionController">Controller providing running and error state for actions.</param>
    /// <param name="ReadCheckState">Reader returning the current checked state for checkable command actions, or <see langword="null"/> when not checkable.</param>
    /// <param name="LoginEnabled">Whether start at login is currently enabled.</param>
    /// <param name="LoginToggleBusy">Whether a login toggle command is currently running.</param>
    internal sealed record State(
        string DisplayName,
        ProblemSplit Split,
        bool CanAcknowledge,
        bool ActionsEnabled,
        IReadOnlyList<TrayPage> Pages,
        IReadOnlyList<TrayAction> Actions,
        TrayActionController ActionController,
        Func<TrayAction, bool?> ReadCheckState,
        bool LoginEnabled,
        bool LoginToggleBusy);

    /// <summary>
    /// Event callbacks invoked by interactive menu items.
    /// </summary>
    /// <param name="OnAcknowledge">Acknowledges a single problem row.</param>
    /// <param name="OnAcknowledgeAll">Acknowledges all active problem rows.</param>
    /// <param name="OnUndo">Removes acknowledgment for a normalized steady cause key.</param>
    /// <param name="OnUndoAll">Clears all acknowledgments.</param>
    /// <param name="OnOpenPage">Opens a status page in the flyout window.</param>
    /// <param name="OnRunAction">Starts a declarative command action.</param>
    /// <param name="OnOpenAction">Opens a declarative file action.</param>
    /// <param name="OnOpenPageApp">Opens or focuses a declarative interactive page app window.</param>
    /// <param name="OnLoginToggle">Toggles start at login.</param>
    /// <param name="OnShowAbout">Opens or focuses the About window.</param>
    /// <param name="OnQuit">Quits the tray application.</param>
    internal sealed record Callbacks(
        Action<TrayRow> OnAcknowledge,
        Action OnAcknowledgeAll,
        Action<string> OnUndo,
        Action OnUndoAll,
        Action<TrayPage> OnOpenPage,
        Action<int, TrayAction> OnRunAction,
        Action<int, TrayAction> OnOpenAction,
        Action<TrayAction> OnOpenPageApp,
        Action<MenuItem> OnLoginToggle,
        Action OnShowAbout,
        Action OnQuit);
}
