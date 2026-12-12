// leaflet.markercluster 2 ships types written for Leaflet 2; this app uses Leaflet 1.9,
// so tsconfig "paths" points the import here, describing just what the app uses.
import * as L from "leaflet";

export interface MarkerCluster extends L.Marker {
  getAllChildMarkers(): L.Marker[];
  getChildCount(): number;
  getBounds(): L.LatLngBounds;
}

export interface MarkerClusterGroupOptions extends L.LayerOptions {
  maxClusterRadius?: number | ((zoom: number) => number);
  iconCreateFunction?: (cluster: MarkerCluster) => L.Icon | L.DivIcon;
  showCoverageOnHover?: boolean;
  zoomToBoundsOnClick?: boolean;
  spiderfyOnMaxZoom?: boolean;
  chunkedLoading?: boolean;
}

export declare class MarkerClusterGroup extends L.FeatureGroup {
  constructor(options?: MarkerClusterGroupOptions);
  addLayers(layers: L.Layer[]): this;
}
