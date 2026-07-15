import zipfile
import os

def main():
    root_dir = os.path.dirname(os.path.abspath(__file__))
    zip_path = os.path.join(root_dir, 'datasets.zip')
    
    if not os.path.exists(zip_path):
        print("datasets.zip not found. Please ensure it is in the root directory.")
        return
        
    print("Extracting datasets.zip...")
    with zipfile.ZipFile(zip_path, 'r') as zip_ref:
        zip_ref.extractall(root_dir)
        
    print("Extraction complete. You can now use the repository.")

if __name__ == "__main__":
    main()
