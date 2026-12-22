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
        // ListView itself is IsTabStop=False; explicitly focus the first realized container, then
        // retry once after layout if the item was not realized yet.
        List.ScrollIntoView(List.Items[0]);
        List.UpdateLayout();
        if (List.ContainerFromItem(List.Items[0]) is Control container && container.Focus(FocusState.Programmatic))
        {
            return;
        }
        List.Focus(FocusState.Programmatic);
        DispatcherQueue.TryEnqueue(Microsoft.UI.Dispatching.DispatcherQueuePriority.Low, () =>
        {
            if (List.Items.Count > 0 && List.ContainerFromItem(List.Items[0]) is Control deferred)
            {
                deferred.Focus(FocusState.Programmatic);
            }
        });
    }

    private void List_ContainerContentChanging(ListViewBase sender, ContainerContentChangingEventArgs args)
    {
        if (args.InRecycleQueue || args.ItemContainer is null) return;
        if (args.Item is ShortcutDescriptor item)
        {
            AutomationProperties.SetName(args.ItemContainer, item.AccessibleText);
        }
    }
}
