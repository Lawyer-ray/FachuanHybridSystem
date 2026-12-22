using Fachuan.Shell.Services;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;

namespace Fachuan.Shell.Views;

/// <summary>Two-column keyboard shortcut reference rendered as a ListView (built-in item UIA peers).</summary>
public sealed partial class ShortcutTableView : UserControl
{
    public ShortcutTableView()
    {
        InitializeComponent();
        List.ItemsSource = ShortcutCatalog.All;
    }

    /// <summary>Moves keyboard focus onto the list so arrow keys read each row.</summary>
    public void FocusFirstRow()
    {
        if (List.Items.Count == 0) return;
        List.Focus(FocusState.Programmatic);
        List.ScrollIntoView(List.Items[0]);
    }

    private void List_ContainerContentChanging(ListViewBase sender, ContainerContentChangingEventArgs args)
    {
        if (args.Item is ShortcutDescriptor item)
        {
            AutomationProperties.SetName(args.ItemContainer, item.AccessibleText);
        }
    }
}
