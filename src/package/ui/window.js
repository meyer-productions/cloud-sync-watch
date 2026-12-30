/* DSM-Fenster: zeigt die eigentliche Oberfläche (index.html) in einem iframe. */
Ext.define("SYNO.SDS.CloudSyncWatch.Instance", {
    extend: "SYNO.SDS.AppInstance",
    appWindowName: "SYNO.SDS.CloudSyncWatch.MainWindow",
    constructor: function () {
        this.callParent(arguments);
    }
});

Ext.define("SYNO.SDS.CloudSyncWatch.MainWindow", {
    extend: "SYNO.SDS.AppWindow",
    constructor: function (config) {
        this.callParent([Ext.apply({
            title: "Cloud Sync Watch",
            width: 980,
            height: 640,
            minWidth: 420,
            minHeight: 400,
            resizable: true,
            maximizable: true,
            minimizable: true,
            layout: "fit",
            items: [{
                xtype: "box",
                autoEl: {
                    tag: "iframe",
                    src: "/webman/3rdparty/CloudSyncWatch/index.html?t=" + Date.now(), // nie aus dem Browser-Cache
                    frameborder: "0",
                    style: "width:100%;height:100%;border:0"
                }
            }]
        }, config)]);
    }
});
